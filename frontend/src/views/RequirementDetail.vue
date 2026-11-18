<template>
  <div v-if="r">
    <div class="page-title">📄 {{ r.code }} {{ r.title }}</div>
    <div class="page-sub">当前 v{{ r.current_version }} · 状态 {{ r.status }}</div>
    <el-row :gutter="16">
      <el-col :span="12">
        <el-card>
          <h3>🧪 关联用例</h3>
          <div v-for="c in r.testcases" :key="c.id">
            <router-link :to="`/testcase/${c.id}`">{{ c.code }} {{ c.title }}</router-link>
            （挂钩时需求版本 v{{ c.linked_requirement_version }}，用例状态 {{ c.status }}）
          </div>
          <h3>🐞 关联 BUG</h3>
          <div v-for="d in r.defects" :key="d.id">
            <router-link :to="`/defect/${d.id}`">{{ d.code }} {{ d.title }}</router-link>（{{ d.status }}）
          </div>
          <h3>➕ 新建关联用例（自动挂到本需求当前版本）</h3>
          <el-input v-model="caseTitle" placeholder="用例标题" style="width:240px" />
          <el-select v-model="caseKind" style="width:100px">
            <el-option label="接口" value="api" /><el-option label="UI" value="ui" /><el-option label="App" value="app" />
          </el-select>
          <el-button type="primary" @click="createCase">创建用例</el-button>
          <div style="margin-top:10px">
            <el-button type="success" @click="smartGen">🤖 智能生成用例（正向/异常/权限/边界）</el-button>
            <span style="margin-left:8px">{{ genMsg || caseMsg }}</span>
          </div>
        </el-card>
      </el-col>
      <el-col :span="12">
        <el-card>
          <h3>🕘 版本历史</h3>
          <div v-for="v in r.versions" :key="v.version_no">
            <b>v{{ v.version_no }}</b> · {{ v.source }} · {{ v.change_note }}
            <pre class="mono" style="white-space:pre-wrap">{{ v.content }}</pre>
          </div>
          <h3>⬆️ 需求升版（自动触发影响分析：关联用例待复核、代码过期）</h3>
          <el-input v-model="content" type="textarea" :rows="5" placeholder="新版本需求内容" />
          <el-input v-model="note" placeholder="变更说明" style="margin:8px 0" />
          <el-button type="primary" @click="upgrade">发布新版本</el-button>
        </el-card>
      </el-col>
    </el-row>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
const r = ref<any>(null); const content = ref(''); const note = ref('')
const caseTitle = ref(''); const caseKind = ref('api'); const caseMsg = ref(''); const genMsg = ref('')
const route = useRoute()
async function load() { r.value = await api.requirement(Number(route.params.id)) }
async function createCase() {
  const res = await api.createTestcase(r.value.project_id, { title: caseTitle.value, kind: caseKind.value, requirement_id: r.value.id })
  caseMsg.value = '已创建 ' + res.code; await load()
}
async function smartGen() {
  const res = await api.genCasesFromRequirement(Number(route.params.id))
  genMsg.value = '已生成 ' + res.created.length + ' 条用例（已挂钩本需求当前版本）'; await load()
}
async function upgrade() { await api.upgradeRequirement(Number(route.params.id), content.value, note.value); await load() }
onMounted(load)
</script>
