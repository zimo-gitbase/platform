<template>
  <div>
    <PageHeader :title="t('members.title')" :crumb="t('members.crumb')" :back="`/report/${pid}`">
      <el-tag v-if="owner" size="large" effect="plain">{{ t('members.ownerTag', { n: owner }) }}</el-tag>
    </PageHeader>

    <div class="panel">
      <div class="panel-head">
        <span class="panel-title">{{ t('members.total', { n: members.length }) }}</span>
        <span class="panel-note" v-if="canManage">{{ t('members.addHint') }}</span>
      </div>
      <el-table :data="members" size="small">
        <el-table-column :label="t('members.colUser')" min-width="200">
          <template #default="s">
            <div class="mcell">
              <span class="mavatar" :class="'r-' + s.row.role">{{ initial(s.row.username) }}</span>
              <span class="mmeta">
                <span class="mname">{{ s.row.username }}</span>
                <span class="msub">{{ s.row.role === 'owner' ? t('members.ownerSub') : t('members.memberSub') }}</span>
              </span>
            </div>
          </template>
        </el-table-column>
        <el-table-column :label="t('members.colRole')" width="140">
          <template #default="s">
            <el-tag size="small" :type="roleTagType(s.row.role)" effect="light">
              {{ roleLabel(s.row.role) }}
            </el-tag>
          </template>
        </el-table-column>
        <el-table-column :label="t('members.colPerm')" min-width="240">
          <template #default="s">
            <span class="mperm">{{ roleDesc(s.row.role) }}</span>
          </template>
        </el-table-column>
        <el-table-column :label="t('common.actions')" width="130" align="right">
          <template #default="s">
            <el-button size="small" text type="danger" :disabled="!canManage || s.row.role === 'owner'"
                       @click="remove(s.row)">
              <el-icon><Delete /></el-icon>{{ t('members.btnRemove') }}
            </el-button>
          </template>
        </el-table-column>
      </el-table>
      <p v-if="!canManage" class="dim" style="margin-top:10px">{{ t('members.manageHint') }}</p>
    </div>

    <div v-if="canManage" class="panel" style="margin-top:16px">
      <div class="panel-head">
        <span class="panel-title">{{ t('members.addTitle') }}</span>
      </div>
      <div class="addform">
        <div class="gfield grow">
          <label>{{ t('members.colUser') }}</label>
          <el-input v-model="username" :placeholder="t('members.usernamePh')" @keyup.enter="add">
            <template #prefix><el-icon><User /></el-icon></template>
          </el-input>
        </div>
        <div class="gfield role">
          <label>{{ t('members.colRole') }}</label>
          <el-select v-model="role">
            <el-option :label="t('members.roleAdmin')" value="admin" />
            <el-option :label="t('members.roleTester')" value="tester" />
            <el-option :label="t('members.roleDeveloper')" value="developer" />
            <el-option :label="t('members.roleViewer')" value="viewer" />
          </el-select>
        </div>
        <el-button type="primary" :loading="busy" class="addbtn" @click="add">
          <el-icon><Plus /></el-icon>{{ t('members.btnAdd') }}
        </el-button>
      </div>
      <div v-if="msg" class="hintbox" style="margin-top:12px;font-size:12px">{{ msg }}</div>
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
          <template #default="s">
            <el-tag v-if="s.row.detail?.role || s.row.detail?.previous_role" size="small"
                    :type="roleTagType(s.row.detail?.role || s.row.detail?.previous_role)" effect="light">
              {{ roleLabel(s.row.detail?.role || s.row.detail?.previous_role) }}
            </el-tag>
            <span v-else class="dim">—</span>
          </template>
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
import { Delete, User, Plus } from '@element-plus/icons-vue'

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

function roleTagType(r: string) {
  return ({ owner: 'success', admin: 'primary', tester: 'warning', developer: 'info', viewer: 'info' } as any)[r] || 'info'
}
function initial(name?: string) {
  return (name || '?').trim().slice(0, 1).toUpperCase()
}
function roleDesc(r: string) {
  return ({
    owner: t('members.descOwner'),
    admin: t('members.descAdmin'),
    tester: t('members.descTester'),
    developer: t('members.descDeveloper'),
    viewer: t('members.descViewer'),
  } as any)[r] || '—'
}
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
.mcell { display: flex; align-items: center; gap: 10px; }
.mavatar {
  width: 30px; height: 30px; border-radius: 9px; display: grid; place-items: center; flex-shrink: 0;
  font-size: 12px; font-weight: 700; color: var(--brand-ink); background: var(--brand-soft);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brand) 16%, transparent);
}
.mavatar.r-owner { background: var(--ok-soft, rgba(16,185,129,.13)); color: var(--ok); }
.mavatar.r-admin { background: var(--ai-soft); color: var(--ai-ink); }
.mavatar.r-tester { background: var(--warn-soft, rgba(245,158,11,.13)); color: var(--warn-ink); }
.mavatar.r-developer { background: var(--surface-2); color: var(--ink-2); }
.mavatar.r-viewer { background: var(--fill-2); color: var(--ink-3); }
.mmeta { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.mname { font-size: 13px; font-weight: 600; color: var(--ink); line-height: 1.35; }
.msub { font-size: 11px; color: var(--ink-3); line-height: 1.35; }
.mperm { font-size: 12px; color: var(--ink-3); }
.addform { display: flex; align-items: flex-end; gap: 12px; flex-wrap: wrap; margin-top: 14px; }
.gfield { display: flex; flex-direction: column; gap: 6px; }
.gfield > label { font-size: 12px; font-weight: 600; color: var(--ink-2); letter-spacing: .01em; }
.gfield.grow { flex: 1; min-width: 220px; }
.gfield.role { width: 160px; }
.addbtn { margin-bottom: 1px; }
@media (max-width: 720px) {
  .gfield.role { width: 100%; }
  .addform .addbtn { width: 100%; }
}
</style>
