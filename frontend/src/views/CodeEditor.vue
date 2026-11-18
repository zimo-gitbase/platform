<template>
  <div v-if="code">
    <h2>{{ code.file_path }}（v{{ code.current_version }}，{{ code.status }}）</h2>
    <p>关联用例 #{{ code.testcase_id }}，经用例可追溯到需求与 BUG。保存即生成新版本，恢复 = 复制旧版为新版。</p>
    <textarea class="code" v-model="content"></textarea>
    <div>
      <el-input v-model="note" placeholder="本次修改说明" style="width:260px" />
      <el-button type="primary" @click="save">保存为新版本</el-button>
      <el-button @click="debug">调试（语法检查）</el-button>
      <span>{{ msg }}</span>
    </div>
    <h3>版本历史</h3>
    <table>
      <tr><th>版本</th><th>来源</th><th>基于用例版本</th><th>恢复自</th><th>说明</th><th>操作</th></tr>
      <tr v-for="v in code.versions" :key="v.version_no">
        <td>v{{ v.version_no }}</td><td>{{ v.source }}</td><td>v{{ v.based_on_testcase_version }}</td>
        <td>{{ v.restored_from ?? '-' }}</td><td>{{ v.change_note }}</td>
        <td><el-button size="small" @click="restore(v.version_no)">恢复此版本</el-button></td>
      </tr>
    </table>
  </div>
</template>
<script setup lang="ts">
import { ref, onMounted } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
const code = ref<any>(null); const content = ref(''); const note = ref(''); const msg = ref('')
const route = useRoute(); const id = Number(route.params.artifactId)
async function load() { code.value = await api.code(id); content.value = code.value.content }
async function save() { const r = await api.saveCode(id, content.value, note.value); msg.value = `已保存为 v${r.version}`; await load() }
async function restore(v: number) { const r = await api.restoreCode(id, v); msg.value = `已恢复 v${v} 为新版本 v${r.version}`; await load() }
async function debug() { const r = await api.debugCode(id); msg.value = `调试：${r.status}，${r.output}` }
onMounted(load)
</script>
