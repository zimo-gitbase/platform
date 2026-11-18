<template>
  <div v-if="d">
    <div class="page-title">🐞 {{ d.code }} {{ d.title }}</div>
    <div class="page-sub">
      状态 <el-tag size="small" :type="statusType(d.status)">{{ statusLabel(d.status) }}</el-tag>
      严重程度 <el-tag size="small" type="danger">{{ severityLabel(d.severity) }}</el-tag>
      当前版本 v{{ d.current_version }}
    </div>
    <el-row :gutter="16">
      <el-col :span="12">
        <el-card>
          <h3>📌 来源需求</h3>
          <div v-for="r in d.requirements" :key="r.id">
            <router-link :to="`/requirement/${r.id}`">{{ r.code }} {{ r.title }}</router-link>
            （BUG 产生时需求 v{{ r.requirement_version }}）
          </div>
          <h3>🧪 触发用例</h3>
          <div v-for="c in d.testcases" :key="c.id">
            <router-link :to="`/testcase/${c.id}`">{{ c.code }} {{ c.title }}</router-link>
            （用例 v{{ c.testcase_version }}）
          </div>
          <h3>👥 指派（多人分工；单人默认自己）</h3>
          <el-input v-model="assignee" placeholder="处理人用户名" style="width:200px" />
          <el-button @click="assign" style="margin-left:8px">指派</el-button>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card v-if="d.fix_suggestion">
          <h3>🛠 修复建议</h3>
          <p>{{ d.fix_suggestion.summary }}</p>
          <p><b>可能根因：</b></p>
          <ul><li v-for="c in d.fix_suggestion.possible_causes" :key="c">{{ c }}</li></ul>
          <p><b>处理步骤：</b></p>
          <ul><li v-for="s in d.fix_suggestion.steps" :key="s">{{ s }}</li></ul>
          <p><b>回归用例：</b>{{ d.fix_suggestion.regression_testcases.map((x:any)=>x.code).join('、') }}</p>
          <el-button type="primary" @click="submitExternal">提交到外部缺陷系统（免审批）</el-button>
          <span v-if="extMsg" style="margin-left:8px">{{ extMsg }}</span>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { statusType, statusLabel, severityLabel } from '../status'
const d = ref<any>(null); const assignee = ref(''); const extMsg = ref(''); const route = useRoute()
async function load() { d.value = await api.defect(Number(route.params.id)) }
async function assign() { await api.assignDefect(Number(route.params.id), assignee.value); await load() }
async function submitExternal() {
  try { const r = await api.submitExternal(Number(route.params.id)); extMsg.value = '已提交，外部编号 ' + (r.external_id || '（对方未返回）') }
  catch (e: any) { extMsg.value = e.message }
}
onMounted(load)
</script>
