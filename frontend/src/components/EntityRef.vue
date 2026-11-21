<template>
  <span
    class="entity-ref"
    :class="['er-' + type, { compact }]"
    :title="tooltipText"
    @click.stop="onClick"
  >
    <span class="er-dot"></span>
    <span class="er-code mono">{{ code || ('#' + id) }}</span>
    <span v-if="version" class="er-ver">v{{ version }}</span>
    <span v-if="title && !compact" class="er-title">{{ title }}</span>
    <span
      v-if="id"
      class="er-jump"
      title="直接进入完整详情页 (或按住 Cmd/Ctrl 点击)"
      @click.stop="onFullPage"
    >↗</span>
  </span>
</template>

<script setup lang="ts">
import { computed } from 'vue'
import { useRouter } from 'vue-router'
import { usePlatformStore } from '../store'
import { openEntityDrawer, entityRouteUrl, type EntityKind } from '../navigation'

const props = defineProps<{
  type: EntityKind
  id?: number
  code?: string
  title?: string
  version?: number
  projectId?: number
  compact?: boolean
}>()

const router = useRouter()
const store = usePlatformStore()

const typeLabel = computed(() => {
  switch (props.type) {
    case 'requirement':
      return '需求'
    case 'testcase':
      return '用例'
    case 'defect':
      return '缺陷'
    case 'code':
      return '代码产物'
    default:
      return '关联对象'
  }
})

const tooltipText = computed(() => {
  const head = `${typeLabel.value} ${props.code || (props.id ? '#' + props.id : '')}`
  const body = props.title ? ` · ${props.title}` : ''
  return `${head}${body}（单击速览抽屉，点击 ↗ 或 Cmd+单击进入完整页）`
})

function onClick(e: MouseEvent) {
  if ((e.metaKey || e.ctrlKey) && props.id) {
    onFullPage()
    return
  }
  openEntityDrawer(
    {
      type: props.type,
      id: props.id,
      code: props.code,
      title: props.title,
      projectId: props.projectId || store.currentId || undefined,
    },
    router
  )
}

function onFullPage() {
  const url = entityRouteUrl({ type: props.type, id: props.id, code: props.code })
  if (url) router.push(url)
}
</script>

<style scoped>
.entity-ref {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  margin: 2px 4px 2px 0;
  border-radius: 6px;
  font-size: 12px;
  line-height: 1.45;
  cursor: pointer;
  user-select: none;
  background: var(--surface-2);
  border: 1px solid var(--line);
  color: var(--ink);
  transition: all 0.14s var(--ease);
  max-width: 100%;
}
.entity-ref:hover {
  border-color: var(--brand);
  background: var(--brand-soft);
  transform: translateY(-0.5px);
  box-shadow: 0 2px 8px -2px rgba(91, 91, 246, 0.25);
}
.er-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
  background: var(--brand);
}
.er-requirement .er-dot {
  background: #38bdf8;
}
.er-testcase .er-dot {
  background: #10b981;
}
.er-defect {
  border-color: rgba(244, 63, 94, 0.28);
  background: var(--danger-soft);
}
.er-defect .er-dot {
  background: var(--danger);
}
.er-defect .er-code {
  color: var(--danger-ink);
}
.er-code {
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.er-ver {
  font-size: 10.5px;
  padding: 0 4px;
  border-radius: 4px;
  background: var(--fill);
  color: var(--ink-2);
}
.er-title {
  color: var(--ink-2);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 210px;
}
.er-jump {
  font-size: 11px;
  color: var(--ink-3);
  padding: 0 2px;
  border-radius: 3px;
  transition: color 0.12s, background 0.12s;
}
.er-jump:hover {
  color: var(--brand);
  background: rgba(91, 91, 246, 0.15);
}
</style>
