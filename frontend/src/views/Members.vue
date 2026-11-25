<template>
  <div>
    <PageHeader :title="t('members.title')" :crumb="t('members.crumb')" :back="`/report/${pid}`">
      <el-tag v-if="owner" size="large" effect="plain">{{ t('members.ownerTag', { n: owner }) }}</el-tag>
    </PageHeader>

    <div class="panel">
      <div class="sb-h">{{ t('members.total', { n: members.length }) }}</div>
      <el-table :data="members" size="small">
        <el-table-column prop="username" :label="t('members.colUser')" min-width="160" />
        <el-table-column :label="t('members.colRole')" width="150">
          <template #default="s">
            <el-tag size="small" :type="s.row.role === 'owner' ? 'success' : 'info'" effect="light">
              {{ roleLabel(s.row.role) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="120">
          <template #default="s">
            <el-button size="small" text type="danger" :disabled="!canManage || s.row.role === 'owner'"
                       @click="remove(s.row)">{{ t('members.btnRemove') }}</el-button>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="!canManage" class="dim" style="margin-top:10px">{{ t('members.manageHint') }}</p>
    </div>

    <div v-if="canManage" class="panel" style="margin-top:16px">
      <div class="sb-h">{{ t('members.addTitle') }}</div>
      <div class="addrow">
        <el-input v-model="username" :placeholder="t('members.usernamePh')" @keyup.enter="add" />
        <el-select v-model="role" style="width:140px">
          <el-option :label="t('members.roleAdmin')" value="admin" />
          <el-option :label="t('members.roleTester')" value="tester" />
          <el-option :label="t('members.roleDeveloper')" value="developer" />
          <el-option :label="t('members.roleViewer')" value="viewer" />
        </el-select>
        <el-button type="primary" :loading="busy" @click="add">{{ t('members.btnAdd') }}</el-button>
      </div>
      <div v-if="msg" class="hintbox" style="margin-top:10px;font-size:12px">{{ msg }}</div>
    </div>

    <div v-if="auditLogs.length" class="panel" style="margin-top:16px">
      <div class="sb-h">成员变更审计记录 ({{ auditLogs.length }})</div>
      <el-table :data="auditLogs" size="small">
        <el-table-column prop="action" label="动作" width="140" />
        <el-table-column prop="actor" label="操作人" width="120" />
        <el-table-column label="目标成员" width="150">
          <template #default="s">{{ s.row.detail?.username || ('User #' + s.row.detail?.user_id) }}</template>
        </el-table-column>
        <el-table-column label="角色" width="130">
          <template #default="s">{{ roleLabel(s.row.detail?.role || s.row.detail?.previous_role || '') }}</template>
        </el-table-column>
        <el-table-column label="时间" min-width="180">
          <template #default="s">{{ (s.row.created_at || '').replace('T', ' ').slice(0, 19) }}</template>
        </el-table-column>
      </el-table>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from '../api'
import { t } from '../i18n'
import PageHeader from '../components/PageHeader.vue'

const route = useRoute()
const pid = computed(() => Number(route.params.projectId))
const members = ref<any[]>([])
const auditLogs = ref<any[]>([])
const owner = ref('')
const canManage = ref(false)
const username = ref('')
const role = ref('tester')
const busy = ref(false)
const msg = ref('')

function roleLabel(r: string) {
  return ({
    owner: t('members.roleOwner'),
    admin: t('members.roleAdmin'),
    tester: t('members.roleTester'),
    developer: t('members.roleDeveloper'),
    viewer: t('members.roleViewer'),
  } as any)[r] || r
}
async function load() {
  const r = await api.projectMembers(pid.value)
  members.value = r.members || []
  auditLogs.value = r.audit_logs || []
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
