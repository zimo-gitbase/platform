<template>
  <div>
    <PageHeader title="项目成员" crumb="概览 · 项目成员" :back="`/report/${pid}`">
      <el-tag v-if="owner" size="large" effect="plain">Owner：{{ owner }}</el-tag>
    </PageHeader>

    <div class="panel">
      <div class="sb-h">成员（{{ members.length }}）</div>
      <el-table :data="members" size="small">
        <el-table-column prop="username" label="用户" min-width="160" />
        <el-table-column label="角色" width="150">
          <template #default="s">
            <el-tag size="small" :type="s.row.role === 'owner' ? 'success' : 'info'" effect="light">
              {{ roleLabel(s.row.role) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="120">
          <template #default="s">
            <el-button size="small" text type="danger" :disabled="!canManage || s.row.role === 'owner'"
                       @click="remove(s.row)">移除</el-button>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="!canManage" class="dim" style="margin-top:10px">只有 Owner/管理员可以管理成员。</p>
    </div>

    <div v-if="canManage" class="panel" style="margin-top:16px">
      <div class="sb-h">添加成员</div>
      <div class="addrow">
        <el-input v-model="username" placeholder="用户名（如 qa-review）" @keyup.enter="add" />
        <el-select v-model="role" style="width:140px">
          <el-option label="管理员" value="admin" />
          <el-option label="测试" value="tester" />
          <el-option label="开发" value="developer" />
          <el-option label="只读" value="viewer" />
        </el-select>
        <el-button type="primary" :loading="busy" @click="add">添加 / 更新</el-button>
      </div>
      <div v-if="msg" class="hintbox" style="margin-top:10px;font-size:12px">{{ msg }}</div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import PageHeader from '../components/PageHeader.vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const members = ref<any[]>([])
const owner = ref('')
const canManage = ref(false)
const username = ref('')
const role = ref('tester')
const busy = ref(false)
const msg = ref('')

function roleLabel(r: string) {
  return ({ owner: 'Owner', admin: '管理员', tester: '测试', developer: '开发', viewer: '只读' } as any)[r] || r
}
async function load() {
  const r = await api.projectMembers(pid.value)
  members.value = r.members || []
  owner.value = r.owner || ''
  canManage.value = !!r.can_manage
}
async function add() {
  if (!username.value.trim()) { msg.value = '先填用户名'; return }
  busy.value = true; msg.value = ''
  try {
    const r = await api.addProjectMember(pid.value, { username: username.value.trim(), role: role.value })
    msg.value = `${r.created ? '已添加' : '已更新'}：${r.username}（${roleLabel(r.role)}）`
    username.value = ''
    await load()
  } catch (e: any) { msg.value = '操作失败：' + e.message }
  finally { busy.value = false }
}
async function remove(row: any) {
  try {
    await api.removeProjectMember(pid.value, row.user_id)
    msg.value = `已移除：${row.username}`
    await load()
  } catch (e: any) { msg.value = '移除失败：' + e.message }
}
onMounted(load)
</script>

<style scoped>
.addrow { display: flex; gap: 10px; }
.addrow .el-input { flex: 1; }
</style>
