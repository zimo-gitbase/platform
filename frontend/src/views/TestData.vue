<template>
  <div>
    <PageHeader crumb="PLATFORM · TEST DATA" title="测试数据工厂" sub="本地规则造数，全部虚构数据（199 号段、example.com 邮箱）。每批带 run 标记，执行完可按批次清理。" />
    <el-row :gutter="16">
      <el-col :span="9">
        <el-card>
          <div class="page-title" style="font-size:16px">生成数据</div>
          <el-form label-width="76px" style="margin-top:12px">
            <el-form-item label="类型">
              <el-select v-model="kind" style="width:100%">
                <el-option label="用户 user" value="user" /><el-option label="订单 order" value="order" />
                <el-option label="商品 product" value="product" /><el-option label="地址 address" value="address" />
              </el-select>
            </el-form-item>
            <el-form-item label="数量"><el-input-number v-model="count" :min="1" :max="500" /></el-form-item>
            <el-form-item label="run 标记"><el-input v-model="runId" placeholder="留空自动生成" /></el-form-item>
            <el-button type="primary" @click="generate">生成一批</el-button>
            <div v-if="msg" :class="{ err: isErr }" style="margin-top:8px">{{ msg }}</div>
          </el-form>
          <pre v-if="preview" class="preview">{{ preview }}</pre>
        </el-card>
      </el-col>
      <el-col :span="15">
        <el-card>
          <div class="page-title" style="font-size:16px">已生成批次</div>
          <el-table :data="batches" size="small" style="margin-top:10px">
            <el-table-column label="批次" width="70"><template #default="s">#{{ s.row.id }}</template></el-table-column>
            <el-table-column label="类型" width="90"><template #default="s">{{ s.row.kind }}</template></el-table-column>
            <el-table-column label="run 标记" min-width="180"><template #default="s">{{ s.row.run_id }}</template></el-table-column>
            <el-table-column label="条数" width="70"><template #default="s">{{ s.row.count }}</template></el-table-column>
            <el-table-column label="时间" width="160"><template #default="s">{{ fmtTime(s.row.created_at) }}</template></el-table-column>
            <el-table-column label="操作" width="150"><template #default="s">
              <el-button size="small" @click="view(s.row.id)">查看</el-button>
              <el-button size="small" type="danger" plain @click="cleanup(s.row.id)">清理</el-button>
            </template></el-table-column>
          </el-table>
          <el-empty v-if="!batches.length" description="还没有造数批次" :image-size="60" />
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { fmtTime } from '../status'
import PageHeader from '../components/PageHeader.vue'
const route = useRoute(); const pid = Number(route.params.projectId)
const kind = ref('user'); const count = ref(10); const runId = ref('')
const batches = ref<any[]>([]); const msg = ref(''); const isErr = ref(false); const preview = ref('')
async function load() { const r = await api.testdataList(pid); batches.value = r.batches }
async function generate() {
  try {
    const r = await api.testdataGenerate(pid, { kind: kind.value, count: count.value, run_id: runId.value || undefined })
    isErr.value = false; msg.value = `已生成 ${r.count} 条（${r.run_id}）`
    preview.value = JSON.stringify(r.records.slice(0, 3), null, 2)
    await load()
  } catch (e: any) { isErr.value = true; msg.value = e.message }
}
async function view(id: number) { const r = await api.testdataDetail(id); preview.value = JSON.stringify(r.records, null, 2) }
async function cleanup(id: number) {
  await api.testdataCleanup(pid, { batch_id: id }); msg.value = '批次已清理'; isErr.value = false; await load()
}
onMounted(load)
</script>
<style scoped>
.preview { background: #f8f9fa; border-radius: 10px; padding: 12px; font-size: 12px; max-height: 300px; overflow: auto; margin-top: 12px; }
.err { color: #d93025; }
</style>
