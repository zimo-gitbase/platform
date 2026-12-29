<template>
  <div v-if="job || error" class="rr" data-testid="tm-reverse-status">
    <div class="rr-head">
      <b v-if="running">正在从源码生成需求</b>
      <span v-else-if="job?.status === 'cancelled'" class="dim">上次源码生成已取消，未写入需求。</span>
      <span v-else-if="job?.status === 'done'" class="dim">上次源码生成已完成，新增 {{ result.created || 0 }} 条</span>
      <span v-else>从源码生成需求</span>
      <span class="rr-spacer"></span>
      <el-button v-if="job?.document_id" size="small" @click="downloadDocument">下载规格书</el-button>
      <template v-if="canWrite && statusKnown">
        <el-button v-if="running" size="small" :loading="cancelling" @click="cancel">取消</el-button>
        <el-button v-else-if="job" size="small" link @click="openDialog">重新生成</el-button>
      </template>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <el-button v-if="!statusKnown && error" size="small" :loading="checking" @click="refresh">重新检查生成状态</el-button>
    <div v-if="running" class="rr-progress">
      <span>{{ job.stage }}<template v-if="job.total">（{{ job.processed }}/{{ job.total }}）</template></span>
      <el-progress :percentage="percent" :indeterminate="!job.total" :show-text="!!job.total" />
    </div>
    <el-alert v-else-if="job?.status === 'failed'" type="error" :closable="false" show-icon title="生成失败" :description="job.error" />
    <details v-else-if="coverage">
      <summary>查看上次生成明细</summary>
      <div class="rr-stats">
        <span>新增 <b>{{ result.created }}</b> 条</span>
        <span v-if="result.upgraded">升级 <b>{{ result.upgraded }}</b> 条</span>
        <span v-if="result.skipped?.length">同名跳过 <b>{{ result.skipped.length }}</b> 条</span>
        <span>覆盖 <b>{{ coverage.covered }}/{{ coverage.total }}</b>（{{ Math.floor(coverage.rate * 100) }}%）</span>
        <span v-for="(stat, kind) in coverage.by_kind" :key="kind" class="dim">{{ kindLabel(String(kind)) }} {{ stat.covered }}/{{ stat.total }}</span>
      </div>
      <el-alert v-if="result.crawl_error" type="warning" :closable="false" show-icon :title="`运行页面：${result.crawl_error}`" />
      <el-collapse v-if="result.missing?.length || result.unread?.length">
        <el-collapse-item v-if="result.missing?.length" :title="`未写进需求的内容（${result.missing.length} 项）`">
          <el-table :data="result.missing" size="small" max-height="320">
            <el-table-column label="类型" width="100"><template #default="{ row }">{{ kindLabel(row.kind) }}</template></el-table-column>
            <el-table-column prop="name" label="内容" min-width="240" show-overflow-tooltip />
            <el-table-column prop="location" label="位置" min-width="200" show-overflow-tooltip />
          </el-table>
        </el-collapse-item>
        <el-collapse-item v-if="result.unread?.length" :title="`未能分析的源码（${result.unread.length} 段）`">
          <div v-for="item in result.unread" :key="item" class="mono">{{ item }}</div>
        </el-collapse-item>
      </el-collapse>
    </details>
  </div>

  <el-dialog v-model="visible" title="从源码生成需求" width="min(560px, calc(100% - 40px))" append-to-body align-center class="tm-form-dialog">
    <el-form label-position="top">
      <el-form-item label="源码目录" required>
        <el-input v-model="form.code_path" placeholder="后端服务器上的绝对路径，如 /srv/projects/shop" />
      </el-form-item>
      <el-form-item label="运行地址">
        <el-input v-model="form.base_url" placeholder="http://localhost:3000（不填则只分析源码）" />
      </el-form-item>
      <el-form-item v-if="form.base_url" label="登录账号（可选，不会保存）">
        <div class="rr-login">
          <el-input v-model="form.username" placeholder="账号" autocomplete="off" />
          <el-input v-model="form.password" type="password" placeholder="密码" autocomplete="new-password" />
        </div>
      </el-form-item>
      <el-checkbox v-model="form.upgrade_existing">同名需求升级为新版本（保留历史版本；不勾选则跳过）</el-checkbox>
      <p class="dim">源码内容会发送给平台配置的大模型。生成完成后，需求会直接写入当前项目。</p>
    </el-form>
    <el-alert v-if="formError" type="error" :closable="false" show-icon :title="formError" />
    <template #footer>
      <el-button @click="visible = false">取消</el-button>
      <el-button type="primary" :loading="starting"  :disabled="!statusKnown || running || !canWrite || !form.code_path.trim()" @click="start">开始生成</el-button>
    </template>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps<{ projectId: number; canWrite: boolean }>()
const emit = defineEmits<{ (e: 'done'): void }>()

const job = ref<any>(null)
const defaults = ref<any>({})
const error = ref('')
const formError = ref('')
const visible = ref(false)
const starting = ref(false)
const cancelling = ref(false)
const form = reactive({ code_path: '', base_url: '', username: '', password: '', upgrade_existing: false })
let timer: number | undefined
let epoch = 0
let disposed = false
const checking = ref(false)
const statusKnown = ref(false)
const current = (n: number, pid: number) => !disposed && n === epoch && pid === props.projectId

const running = computed(() => job.value?.status === 'running')
const result = computed(() => job.value?.result || {})
const coverage = computed(() => (job.value?.status === 'done' ? result.value.coverage : null))
const percent = computed(() => (job.value?.total ? Math.round((job.value.processed / job.value.total) * 100) : 30))
const kindLabel = (kind: string) =>
  ({ api: '接口', table: '数据表', page: '页面', view: '运行视图', behavior: '业务行为' } as Record<string, string>)[kind] || kind

async function refresh() {
  if (disposed || starting.value || cancelling.value) return
  window.clearTimeout(timer)
  const pid = props.projectId, n = ++epoch
  if (!pid) return
  const wasRunning = running.value
  checking.value = true
  try {
    const res: any = await api.reverseRequirements(pid)
    if (!current(n, pid)) return
    if (!res || !Object.prototype.hasOwnProperty.call(res, 'job') ||
        (res.job !== null && !['running', 'done', 'failed', 'cancelled'].includes(res.job?.status))) {
      throw new Error('任务状态返回不完整')
    }
    job.value = res.job
    defaults.value = res.defaults || {}
    statusKnown.value = true
    error.value = ''
    if (wasRunning && !running.value) emit('done')
  } catch (e: any) {
    if (!current(n, pid)) return
    statusKnown.value = false
    error.value = '读取生成进度失败：' + (e?.message || e)
  } finally {
    if (current(n, pid)) {
      checking.value = false
      if (running.value) timer = window.setTimeout(refresh, 3000)
    }
  }
}

defineExpose({ openDialog, running, statusKnown, checking, refresh })

function openDialog() {
  if (!props.canWrite || !statusKnown.value || running.value || starting.value || cancelling.value) return
  Object.assign(form, {
    code_path: defaults.value.code_path || '', base_url: defaults.value.base_url || '',
    username: '', password: '', upgrade_existing: false,
  })
  formError.value = ''
  visible.value = true
}

async function start() {
  if (!props.canWrite || !statusKnown.value || running.value || starting.value || !form.code_path.trim()) return
  const pid = props.projectId, n = ++epoch
  window.clearTimeout(timer)
  starting.value = true
  checking.value = false
  formError.value = ''
  try {
    const res = await api.startReverseRequirements(pid, { ...form })
    if (!current(n, pid)) return
    if (!res || !['running','done','failed','cancelled'].includes(res.status)) throw new Error('生成任务状态未确认，请重新检查')
    job.value = res
    statusKnown.value = true
    visible.value = false
  } catch (e: any) {
    if (!current(n, pid)) return
    formError.value = e?.message || String(e)
    statusKnown.value = false // ambiguous admission: verify before another start
  } finally {
    if (current(n, pid)) {
      form.password = ''
      starting.value = false
      timer = window.setTimeout(refresh, 1500)
    }
  }
}

async function cancel() {
  if (!props.canWrite || !statusKnown.value || !running.value || cancelling.value) return
  const pid = props.projectId, n = ++epoch, id = job.value.id
  window.clearTimeout(timer)
  cancelling.value = true
  checking.value = false
  try {
    await api.cancelReverseRequirements(pid, id)
  } catch (e: any) {
    if (current(n, pid)) error.value = '取消失败：' + (e?.message || e)
  } finally {
    if (current(n, pid)) {
      cancelling.value = false
      await refresh()
    }
  }
}

async function downloadDocument() {
  try {
    const doc: any = await api.reverseRequirementsDocument(props.projectId, job.value.id)
    const link = document.createElement('a')
    link.href = URL.createObjectURL(new Blob([doc.content], { type: 'text/markdown' }))
    link.download = `${doc.title.replace(/[\\/:]/g, '-')}.md`
    link.click()
    URL.revokeObjectURL(link.href)
  } catch (e: any) {
    error.value = '下载失败：' + (e?.message || e)
  }
}

watch(() => props.projectId, () => {
  ++epoch
  window.clearTimeout(timer)
  job.value = null; defaults.value = {}; statusKnown.value = false; checking.value = false
  starting.value = false; cancelling.value = false; error.value = ''; formError.value = ''
  visible.value = false; form.password = ''
  void refresh()
}, { immediate: true })
onBeforeUnmount(() => { disposed = true; ++epoch; window.clearTimeout(timer); form.password = '' })
</script>

<style scoped>
.rr { padding: 8px 0 14px; margin-bottom: 12px; border-bottom: 1px solid var(--line-soft); display: grid; gap: 10px; font-size: 13px; }
.rr-head { display: flex; align-items: center; gap: 8px; }
.rr-spacer { flex: 1; }
.rr summary { cursor: pointer; color: var(--ink-2); }
.rr-stats { margin-top: 8px; display: flex; flex-wrap: wrap; gap: 6px 16px; }
.rr-login { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; width: 100%; }
@media (max-width: 760px) { .rr-head { flex-wrap: wrap; } }
</style>
