<template>
  <div>
    <PageHeader :crumb="t('testdata.crumb')" :title="t('testdata.title')"
      :sub="t('testdata.sub')">
    </PageHeader>

    <div class="cols">
      <div class="panel">
        <div class="panel-head"><div class="left"><span class="panel-title">{{ t('testdata.genConfig') }}</span></div></div>
        <el-form label-position="top">
          <el-form-item :label="t('testdata.dataKind')">
            <div class="kinds">
              <button v-for="k in kinds" :key="k.key" class="kind" :class="{ on: kind === k.key }" @click="kind = k.key">
                <el-icon><component :is="k.icon" /></el-icon><b>{{ t(k.name) }}</b><i>{{ t(k.desc) }}</i>
              </button>
            </div>
          </el-form-item>
          <div class="formgrid">
            <el-form-item :label="t('testdata.count')"><el-input-number v-model="count" :min="1" :max="500" style="width:100%" /></el-form-item>
            <el-form-item :label="t('testdata.runTag')"><el-input v-model="runId" :placeholder="t('testdata.runTagPh')" /></el-form-item>
          </div>
          <el-button type="primary" size="large" style="width:100%" :loading="busy" @click="generate">
            <el-icon><MagicStick /></el-icon>{{ t('testdata.generate') }}
          </el-button>
          <div v-if="msg" class="callout" :class="isErr ? 'danger' : 'plain'" style="margin-top:12px">{{ msg }}</div>
          <p class="panel-note" style="margin-top:12px">{{ t('testdata.genNote') }}</p>
        </el-form>
      </div>

      <div class="panel">
        <div class="panel-head">
          <div class="left"><span class="panel-title">{{ t('testdata.previewHead') }}</span></div>
          <el-tag v-if="preview" size="small" type="info">JSON</el-tag>
        </div>
        <pre v-if="preview" class="preview">{{ preview }}</pre>
        <div v-else class="empty">
          <div class="art"><el-icon :size="22"><Coin /></el-icon></div>
          <div class="t">{{ t('testdata.emptyPreviewTitle') }}</div>
          <div class="d">{{ t('testdata.emptyPreviewDesc') }}</div>
        </div>
      </div>
    </div>

    <div class="panel" style="margin-top:18px">
      <div class="panel-head">
        <div class="left"><span class="panel-title">{{ t('testdata.batchesHead') }}</span><span class="section-sub">{{ t('testdata.batchesCount', { n: batches.length }) }}</span></div>
      </div>
      <el-table :data="batches" size="small" v-if="batches.length">
        <el-table-column :label="t('testdata.colBatch')" width="84"><template #default="s"><span class="chip">#{{ s.row.id }}</span></template></el-table-column>
        <el-table-column :label="t('testdata.colKind')" width="100"><template #default="s"><span class="chip">{{ kindName(s.row.kind) }}</span></template></el-table-column>
        <el-table-column :label="t('testdata.runTag')" min-width="200"><template #default="s"><span class="mono">{{ s.row.run_id }}</span></template></el-table-column>
        <el-table-column :label="t('testdata.colRows')" width="80" align="center"><template #default="s"><b>{{ s.row.count }}</b></template></el-table-column>
        <el-table-column :label="t('testdata.colTime')" width="170"><template #default="s"><span class="dim">{{ fmtTime(s.row.created_at) }}</span></template></el-table-column>
        <el-table-column label="" width="170" align="right">
          <template #default="s">
            <el-button size="small" @click="view(s.row.id)">{{ t('testdata.view') }}</el-button>
            <el-button size="small" type="danger" plain @click="cleanup(s.row.id)">{{ t('testdata.cleanup') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <div v-else class="empty">
        <div class="art"><el-icon :size="22"><Coin /></el-icon></div>
        <div class="t">{{ t('testdata.emptyBatchesTitle') }}</div>
        <div class="d">{{ t('testdata.emptyBatchesDesc') }}</div>
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import { fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
import { Coin, MagicStick, User, ShoppingCart, Goods, Location } from '@element-plus/icons-vue'

const route = useRoute(); const pid = Number(route.params.projectId)
const kind = ref('user'); const count = ref(10); const runId = ref('')
const batches = ref<any[]>([]); const msg = ref(''); const isErr = ref(false); const preview = ref('')
const busy = ref(false)
const kinds = [
  { key: 'user', name: 'testdata.kindUser', desc: 'testdata.kindUserDesc', icon: User },
  { key: 'order', name: 'testdata.kindOrder', desc: 'testdata.kindOrderDesc', icon: ShoppingCart },
  { key: 'product', name: 'testdata.kindProduct', desc: 'testdata.kindProductDesc', icon: Goods },
  { key: 'address', name: 'testdata.kindAddress', desc: 'testdata.kindAddressDesc', icon: Location },
]
function kindName(k: string) { return t((kinds.find((x) => x.key === k) || { name: k }).name) }
async function load() { const r = await api.testdataList(pid); batches.value = r.batches }
async function generate() {
  busy.value = true
  try {
    const r = await api.testdataGenerate(pid, { kind: kind.value, count: count.value, run_id: runId.value || undefined })
    isErr.value = false; msg.value = `已生成 ${r.count} 条（${r.run_id}）`
    preview.value = JSON.stringify(r.records.slice(0, 3), null, 2)
    await load()
  } catch (e: any) { isErr.value = true; msg.value = e.message }
  finally { busy.value = false }
}
async function view(id: number) { const r = await api.testdataDetail(id); preview.value = JSON.stringify(r.records, null, 2) }
async function cleanup(id: number) {
  await api.testdataCleanup(pid, { batch_id: id }); msg.value = '批次已清理'; isErr.value = false; await load()
}
onMounted(load)
</script>

<style scoped>
.cols { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1fr); gap: 18px; align-items: start; }
@media (max-width: 1000px) { .cols { grid-template-columns: minmax(0, 1fr); } }
.kinds { display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 8px; width: 100%; }
@media (max-width: 700px) { .kinds { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
.kind {
  display: flex; flex-direction: column; align-items: flex-start; gap: 3px; padding: 12px;
  border: none; border-radius: 11px; background: var(--surface-2); cursor: pointer; font-family: inherit;
  transition: all .18s var(--ease);
}
.kind .el-icon { font-size: 17px; color: var(--ink-3); margin-bottom: 3px; }
.kind b { font-size: 13px; font-weight: 600; color: var(--ink); }
.kind i { font-style: normal; font-size: 10.5px; color: var(--ink-3); }
.kind:hover { background: var(--fill-2); }
.kind.on { background: var(--brand-soft); box-shadow: inset 0 0 0 1px rgba(0,122,255,.22); }
.kind.on .el-icon, .kind.on b { color: var(--brand-ink); }
.formgrid { display: grid; grid-template-columns: 120px minmax(0, 1fr); gap: 12px; }
.preview {
  margin: 0; min-height: 220px; max-height: 400px; overflow: auto;
  background: #1c1c1e; color: #f2f2f7; border-radius: 12px; padding: 16px;
  font-family: "SF Mono", ui-monospace, Menlo, monospace; font-size: 12.2px; line-height: 1.7;
  white-space: pre-wrap; word-break: break-word;
  box-shadow: inset 0 1px 0 rgba(255,255,255,.06);
}
</style>
