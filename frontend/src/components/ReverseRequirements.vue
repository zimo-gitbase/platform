<template>
  <div class="rr">
    <div class="rr-head">
      <div>
        <b>从被测对象生成需求</b>
        <span class="dim">按源码和可选的运行线索生成候选，自动入库。线索关联只核对文字与引用，业务含义待复核。</span>
      </div>
      <span class="rr-spacer"></span>
      <el-button v-if="job?.document_id" size="small" @click="downloadDocument">下载规格书</el-button>
      <el-button v-if="running" size="small" :loading="cancelling" @click="cancel">取消</el-button>
      <el-button v-else size="small" type="primary" @click="openDialog">{{ job ? '重新生成' : '开始生成' }}</el-button>
    </div>

    <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" />
    <div v-if="running" class="rr-progress">
      <span>{{ job.stage }}<template v-if="job.total">（{{ job.processed }}/{{ job.total }}）</template></span>
      <el-progress :percentage="percent" :indeterminate="!job.total" :show-text="!!job.total" />
    </div>
    <el-alert v-else-if="job?.status === 'failed'" type="error" :closable="false" show-icon title="生成失败" :description="job.error" />
    <div v-else-if="job?.status === 'cancelled'" class="dim">上次任务已取消，未写入需求。</div>
    <template v-else-if="coverage">
      <div class="rr-stats">
        <span>新增 <b>{{ result.created }}</b> 条</span>
        <span v-if="result.upgraded">升级 <b>{{ result.upgraded }}</b> 条</span>
        <span v-if="result.skipped?.length">同名跳过 <b>{{ result.skipped.length }}</b> 条</span>
        <span>线索关联 <b>{{ coverage.covered }}/{{ coverage.total }}</b>（{{ Math.floor(coverage.rate * 100) }}%）</span>
        <span v-for="(stat, kind) in coverage.by_kind" :key="kind" class="dim">{{ kindLabel(String(kind)) }} {{ stat.covered }}/{{ stat.total }}</span>
      </div>
      <el-alert v-if="result.crawl_error" type="warning" :closable="false" show-icon :title="`运行页面：${result.crawl_error}`" />
      <el-collapse v-if="result.missing?.length || result.unread?.length">
        <el-collapse-item v-if="result.missing?.length" :title="`尚未关联的线索（${result.missing.length} 项）`">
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
    </template>

    <el-dialog v-model="visible" title="从被测对象生成需求" width="560px">
      <el-form label-position="top">
        <el-form-item label="源码目录" required>
          <el-input v-model="form.code_path" placeholder="后端服务器上的绝对路径，如 /srv/projects/shop" />
        </el-form-item>
        <el-form-item label="运行地址">
          <el-input v-model="form.base_url" placeholder="http://localhost:3000（不填则只分析源码）" />
        </el-form-item>
        <p v-if="form.base_url" class="dim">仅限授权环境。跟随同源导航和页签，拦截写请求与重定向。填写账号后，登录期间允许同源 POST。请确认读取操作无副作用。</p>
        <el-form-item v-if="form.base_url" label="登录账号（可选，不会保存）">
          <div class="rr-login">
            <el-input v-model="form.username" placeholder="账号" autocomplete="off" />
            <el-input v-model="form.password" type="password" placeholder="密码" autocomplete="new-password" />
          </div>
        </el-form-item>
        <el-checkbox v-model="form.upgrade_existing">同名需求升级为新版本（保留历史版本；不勾选则跳过）</el-checkbox>
        <p class="dim">源码内容会发送给平台配置的大模型。</p>
      </el-form>
      <el-alert v-if="formError" type="error" :closable="false" show-icon :title="formError" />
      <template #footer>
        <el-button @click="visible = false">取消</el-button>
        <el-button type="primary" :loading="starting" :disabled="!form.code_path.trim()" @click="start">开始生成</el-button>
      </template>
    </el-dialog>
  </div>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, reactive, ref, watch } from 'vue'
import { api } from '../api'

const props = defineProps<{ projectId: number }>()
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

const running = computed(() => job.value?.status === 'running')
const result = computed(() => job.value?.result || {})
const coverage = computed(() => (job.value?.status === 'done' ? result.value.coverage : null))
const percent = computed(() => (job.value?.total ? Math.round((job.value.processed / job.value.total) * 100) : 30))
const kindLabel = (kind: string) =>
  ({ api: '接口', table: '数据表', page: '页面', view: '运行视图', behavior: '业务行为' } as Record<string, string>)[kind] || kind

async function refresh() {
  window.clearTimeout(timer)
  const pid = props.projectId
  const wasRunning = running.value
  try {
    const res: any = await api.reverseRequirements(pid)
    if (pid !== props.projectId) return
    job.value = res.job
    defaults.value = res.defaults || {}
    error.value = ''
    if (wasRunning && job.value?.status === 'done') emit('done')
  } catch (e: any) {
    if (pid !== props.projectId) return
    error.value = '读取生成进度失败：' + (e?.message || e)
  }
  if (running.value) timer = window.setTimeout(refresh, 3000)
}

function openDialog() {
  Object.assign(form, {
    code_path: defaults.value.code_path || '', base_url: defaults.value.base_url || '',
    username: '', password: '', upgrade_existing: false,
  })
  formError.value = ''
  visible.value = true
}

async function start() {
  starting.value = true
  formError.value = ''
  try {
    job.value = await api.startReverseRequirements(props.projectId, { ...form })
    form.password = ''
    visible.value = false
    timer = window.setTimeout(refresh, 1500)
  } catch (e: any) {
    formError.value = e?.message || String(e)
  } finally {
    starting.value = false
  }
}

async function cancel() {
  cancelling.value = true
  try {
    await api.cancelReverseRequirements(props.projectId, job.value.id)
    await refresh()
  } catch (e: any) {
    error.value = '取消失败：' + (e?.message || e)
  } finally {
    cancelling.value = false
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

watch(() => props.projectId, () => { job.value = null; refresh() }, { immediate: true })
onBeforeUnmount(() => window.clearTimeout(timer))
</script>

<style scoped>
.rr { padding: 14px 0; border-bottom: 1px solid var(--line-soft); display: grid; gap: 10px; font-size: 13px; }
.rr-head { display: flex; align-items: center; gap: 8px; }
.rr-head .dim { margin-left: 10px; }
.rr-spacer { flex: 1; }
.rr-stats { display: flex; flex-wrap: wrap; gap: 6px 16px; }
.rr-login { display: grid; grid-template-columns: 1fr 1fr; gap: 10px; width: 100%; }
@media (max-width: 760px) { .rr-head { flex-wrap: wrap; } }
</style>
