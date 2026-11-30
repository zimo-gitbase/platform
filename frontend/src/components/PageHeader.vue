<template>
  <div class="ph">
    <div class="ph-main">
      <div class="ph-top">
        <button
          v-if="showBack"
          class="back-pill"
          :title="backTooltip"
          @click="goBack"
        >
          <el-icon><ArrowLeft /></el-icon>
          <span>{{ backLabel }}</span>
        </button>
        <div v-if="crumb" class="ph-crumb">
          <template v-for="(seg, i) in crumbSegs" :key="i">
            <span class="seg">{{ seg }}</span>
            <span v-if="i < crumbSegs.length - 1" class="slash">/</span>
          </template>
        </div>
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

const crumbSegs = computed(() => (props.crumb || '').split('·').map((s) => s.trim()).filter(Boolean))
function goBack() {
  smartBack(router, props.back, store.currentId || undefined)
}
</script>

<style scoped>
.ph {
  display: flex; justify-content: space-between; align-items: flex-end;
  gap: 16px 28px; margin-bottom: 24px; flex-wrap: wrap;
}
.ph-main { flex: 1 1 380px; min-width: 300px; }
.ph-top { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; min-height: 26px; flex-wrap: wrap; }
.back-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  flex-shrink: 0;
  cursor: pointer;
  transition: all .15s var(--ease);
}
.back-pill:hover {
  border-color: var(--brand);
  color: var(--brand);
  background: var(--brand-soft);
  transform: translateX(-1px);
}
.ph-crumb {
  display: flex; align-items: center; gap: 5px; font-size: 12px; color: var(--ink-3);
  letter-spacing: -.005em;
}
.ph-crumb .seg { white-space: nowrap; }
.ph-crumb .slash { color: var(--ink-4); }
.ph-crumb .seg:last-child { color: var(--ink-2); font-weight: 500; }
.ph-title {
  font-size: 31px; font-weight: 700; letter-spacing: -.032em; line-height: 1.1;
  color: var(--ink); margin: 0;
}
.ph-sub {
  color: var(--ink-2); font-size: 14px; line-height: 1.55; margin: 8px 0 0;
  max-width: 720px; letter-spacing: -.005em;
}
.ph-actions { display: flex; align-items: center; justify-content: flex-end; gap: 8px; flex: 0 1 auto; padding-bottom: 3px; flex-wrap: wrap; max-width: 100%; }
</style>
