<template>
  <el-drawer
    v-model="visible"
    :size="'min(1180px, 94vw)'"
    append-to-body
    destroy-on-close
    data-testid="prd-preview-drawer"
    class="prd-drawer"
  >
    <template #header>
      <div class="prd-drawer-head">
        <div>
          <div class="prd-drawer-title-row">
            <span class="prd-drawer-title">{{ title || '产品需求文档（PRD）预览' }}</span>
            <el-tag
              v-if="syncBadgeText"
              size="small"
              :type="isSynced ? 'success' : 'warning'"
              effect="plain"
              data-testid="prd-sync-badge"
            >{{ syncBadgeText }}</el-tag>
          </div>
          <div v-if="subtitle" class="prd-drawer-sub">{{ subtitle }}</div>
        </div>
        <div class="prd-drawer-actions">
          <el-button size="small" :disabled="!markdown" @click="copyAll">复制全文</el-button>
          <el-button size="small" type="primary" :disabled="!canDownload" @click="download">下载 .md</el-button>
        </div>
      </div>
    </template>

    <div v-loading="loading" class="prd-drawer-body">
      <el-alert v-if="error" type="error" :closable="false" show-icon :title="error" style="margin-bottom: 12px;" />
      <PrdMarkdownView v-else :content="markdown" />
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ElMessage } from 'element-plus'
import PrdMarkdownView from './PrdMarkdownView.vue'
import { api, downloadMiningPrd, downloadRequirementDocument } from '../api'

const props = defineProps<{
  modelValue: boolean
  runId?: number | null
  documentId?: number | null
  title?: string
  subtitle?: string
}>()
const emit = defineEmits<{ (e: 'update:modelValue', v: boolean): void }>()

const visible = computed({
  get: () => props.modelValue,
  set: (v) => emit('update:modelValue', v),
})

const loading = ref(false)
const error = ref('')
const markdown = ref('')
const isSynced = ref<boolean | null>(null)
const syncedReqCount = ref(0)
const canDownload = computed(() => Boolean(props.runId || props.documentId) && Boolean(markdown.value))
const syncBadgeText = computed(() => {
  if (isSynced.value === null || !markdown.value) return ''
  if (isSynced.value) {
    return syncedReqCount.value > 0
      ? `已与需求列表同步 · ${syncedReqCount.value} 条`
      : '已归档 PRD'
  }
  return '草稿 · 尚未入库同步'
})

async function loadContent() {
  if (!props.modelValue) return
  markdown.value = ''
  error.value = ''
  isSynced.value = null
  syncedReqCount.value = 0
  if (!props.runId && !props.documentId) {
    error.value = '未指定可预览的挖掘任务或 PRD 文档'
    return
  }
  loading.value = true
  try {
    if (props.runId) {
      const res: any = await api.miningRunPrd(props.runId)
      markdown.value = String(res?.content || '')
      isSynced.value = Boolean(res?.is_synced)
      syncedReqCount.value = Number(res?.synced_req_count || 0)
    } else if (props.documentId) {
      const res: any = await api.requirementDocumentDetail(props.documentId)
      markdown.value = String(res?.content || '')
      isSynced.value = true
    }
    if (!markdown.value.trim()) {
      error.value = '该文档正文为空，请重新执行双源挖掘生成 PRD'
    }
  } catch (e: any) {
    error.value = e?.message || '读取 PRD 失败'
  } finally {
    loading.value = false
  }
}

async function copyAll() {
  try {
    await navigator.clipboard.writeText(markdown.value)
    ElMessage.success('已复制完整 PRD Markdown')
  } catch {
    ElMessage.warning('当前浏览器环境不允许自动复制，请点下载 .md')
  }
}

async function download() {
  try {
    if (props.runId) await downloadMiningPrd(props.runId)
    else if (props.documentId) await downloadRequirementDocument(props.documentId)
  } catch (e: any) {
    ElMessage.error(e?.message || '下载失败')
  }
}

watch(
  () => [props.modelValue, props.runId, props.documentId],
  () => { loadContent() },
  { immediate: true },
)
</script>

<style scoped>
.prd-drawer-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  width: 100%;
  padding-right: 12px;
}
.prd-drawer-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.prd-drawer-title {
  font-size: 16px;
  font-weight: 700;
  color: var(--ink, #eef8f3);
}
.prd-drawer-sub {
  font-size: 12px;
  color: var(--ink-3, #8fa69b);
  margin-top: 2px;
}
.prd-drawer-actions {
  display: flex;
  gap: 8px;
  flex-shrink: 0;
}
.prd-drawer-body {
  height: 100%;
  min-height: 0;
  overflow: hidden;
  display: flex;
  flex-direction: column;
}
</style>

<style>
.prd-drawer .el-drawer__body {
  overflow: hidden !important;
  padding: 12px 20px 18px !important;
  display: flex;
  flex-direction: column;
}
</style>
