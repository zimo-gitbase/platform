<template>
  <div class="ph">
    <div class="ph-main">
      <div v-if="showBack" class="ph-top">
        <button
          class="back-pill"
          :title="backTooltip"
          @click="goBack"
        >
          <el-icon><ArrowLeft /></el-icon>
          <span>{{ backLabel }}</span>
        </button>
      </div>
      <h1 class="ph-title">{{ title }}</h1>
      <p v-if="sub" class="ph-sub">{{ sub }}</p>
    </div>
    <div class="ph-actions"><slot /></div>
  </div>
</template>

<script setup lang="ts">
import { computed, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ArrowLeft } from '@element-plus/icons-vue'
import { usePlatformStore } from '../store'
import { getPreviousNavItem, setCurrentEntityTitle, smartBack } from '../navigation'

const props = defineProps<{ title: string; sub?: string; crumb?: string; back?: string }>()
const router = useRouter()
const route = useRoute()
const store = usePlatformStore()

watch(
  () => props.title,
  (val) => {
    if (val) setCurrentEntityTitle(val)
  },
  { immediate: true }
)

const prevItem = computed(() => getPreviousNavItem())
const showBack = computed(() => Boolean(props.back || (prevItem.value && route.path !== '/')))
const backLabel = computed(() => {
  if (prevItem.value) return `返回：${prevItem.value.title}`
  return '返回上一页'
})
const backTooltip = computed(() =>
  prevItem.value ? `按进入顺序回退至 ${prevItem.value.title} (${prevItem.value.fullPath})` : '返回上级页面'
)

function goBack() {
  smartBack(router, props.back, store.currentId || undefined)
}
</script>

<style scoped>
.ph {
  display: flex; justify-content: space-between; align-items: flex-end;
  gap: 18px 28px; margin-bottom: 26px; flex-wrap: wrap;
  animation: fadeUp .42s var(--ease-out) both;
}
.ph-main { flex: 1 1 380px; min-width: 300px; }
.ph-top { display: flex; align-items: center; gap: 10px; margin-bottom: 10px; min-height: 26px; flex-wrap: wrap; }
.back-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 27px;
  padding: 0 11px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  font-weight: 550;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  backdrop-filter: blur(12px);
  transition: all var(--dur-fast) var(--ease);
}
.back-pill:hover {
  border-color: rgba(52, 211, 153, .45);
  color: var(--brand-ink);
  background: var(--brand-soft);
  transform: translateX(-2px);
  box-shadow: 0 8px 18px -14px rgba(52, 211, 153, .9);
}
.back-pill .el-icon { transition: transform var(--dur) var(--ease-spring); }
.back-pill:hover .el-icon { transform: translateX(-2px); }
.ph-title {
  display: inline-block;
  font-size: 34px; font-weight: 760; letter-spacing: -.042em; line-height: 1.06;
  color: var(--ink); margin: 0;
  background: linear-gradient(180deg, var(--ink) 34%, color-mix(in srgb, var(--ink) 62%, var(--brand)) 100%);
  -webkit-background-clip: text; background-clip: text; -webkit-text-fill-color: transparent;
}
.ph-sub {
  color: var(--ink-2); font-size: 14.5px; line-height: 1.6; margin: 9px 0 0;
  max-width: 740px; letter-spacing: -.005em;
}
.ph-actions { display: flex; align-items: center; justify-content: flex-end; gap: 9px; flex: 0 1 auto; padding-bottom: 3px; flex-wrap: wrap; max-width: 100%; }
</style>
