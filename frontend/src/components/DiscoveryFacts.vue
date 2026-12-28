<template>
  <section class="facts">
    <div class="heading">
      <strong>采集 #{{ index.run_id }} · {{ index.facts.length }} 条事实</strong>
      <el-checkbox v-model="gaps">仅看未关联线索（{{ index.unlinked }}）</el-checkbox>
      <el-input v-model="search" placeholder="搜索证据编号、文件、方法或动作" clearable style="max-width:320px"/>
    </div>
    <p>这里记录本次实际读取的内容。关联表示存在引用，不能证明需求完整或已通过验收。</p>
    <ul v-if="index.gaps.length"><li v-for="note in index.gaps" :key="note">{{ note }}</li></ul>
    <el-table :data="rows.slice((page-1)*25,page*25)" stripe size="small" max-height="385">
      <el-table-column label="来源" width="116" prop="kind" />
      <el-table-column label="观察内容" min-width="230">
        <template #default="{row}">
          <small v-if="row.operation && !row.detail.includes(row.operation)" class="operation">{{ row.operation }}</small>
          {{ row.detail }}
        </template>
      </el-table-column>
      <el-table-column label="来源编号与位置" min-width="180" prop="ref" />
      <el-table-column label="证据编号与版本" width="190">
        <template #default="{row}">
          <code>{{ row.id }}</code><br>
          <small :title="row.version">内容 {{ row.version.slice(0,12) }}</small>
          <small v-if="row.commit"> · Git {{ row.commit.slice(0,8) }}</small>
        </template>
      </el-table-column>
      <el-table-column label="关联候选" min-width="145">
        <template #default="{row}">
          <span v-if="!row.links.length">尚未关联</span>
          <div v-for="key in row.links" :key="key">{{ titles.get(key) }}</div>
        </template>
      </el-table-column>
    </el-table>
    <el-pagination v-model:current-page="page" :page-size="25" :total="rows.length" layout="total, prev, pager, next"/>
  </section>
</template>
<script setup lang="ts">
import { computed, ref, watch } from 'vue'
const props = defineProps<{index:any; drafts:any[]}>()
const gaps = ref(false), search = ref(''), page = ref(1)
const titles = computed(() => new Map(props.drafts.map(d => [d.origin_key,d.title])))
const rows = computed(() => props.index.facts.filter((f:any) =>
  (!gaps.value || !f.links.length) && [f.ref,f.kind,f.detail,f.id,f.operation,f.version,f.commit].join(' ').toLowerCase().includes(search.value.trim().toLowerCase())))
watch([gaps,search],()=>{page.value=1})
</script>
<style scoped>
.heading {display:flex;align-items:center;gap:16px;flex-wrap:wrap;justify-content:space-between}
.facts p,.facts small {color:var(--ink-2)}
.facts ul {display:flex;flex-wrap:wrap;gap:6px 28px;padding:10px 26px;color:var(--ink);background:rgba(215,152,24,.12);border:1px solid rgba(215,152,24,.4);border-radius:6px}
.operation {display:block;font-family:monospace}
.facts {font-size:13px;overflow-wrap:anywhere}
.el-pagination {margin-top:12px;justify-content:flex-end}
</style>
