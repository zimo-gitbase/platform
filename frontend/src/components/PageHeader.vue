<template>
  <div class="ph">
    <div class="ph-main">
      <div class="ph-top">
        <button v-if="back" class="icon-btn back" title="返回上一页" @click="goBack">
          <el-icon><ArrowLeft /></el-icon>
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
import { computed } from 'vue'
import { useRouter } from 'vue-router'

const props = defineProps<{ title: string; sub?: string; crumb?: string; back?: string }>()
const router = useRouter()
const crumbSegs = computed(() => (props.crumb || '').split('·').map((s) => s.trim()).filter(Boolean))
function goBack() { props.back ? router.push(props.back) : router.back() }
</script>

<style scoped>
.ph {
  display: flex; justify-content: space-between; align-items: flex-end;
  gap: 24px; margin-bottom: 22px;
}
.ph-main { min-width: 0; }
.ph-top { display: flex; align-items: center; gap: 8px; margin-bottom: 6px; min-height: 26px; }
.ph-crumb { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3); letter-spacing: .01em; }
.ph-crumb .seg { white-space: nowrap; }
.ph-crumb .slash { color: #cdd2da; }
.ph-crumb .seg:last-child { color: var(--ink-2); font-weight: 550; }
.ph-title {
  font-size: 27px; font-weight: 650; letter-spacing: -.025em; line-height: 1.22;
  color: var(--ink); margin: 0;
}
.ph-sub {
  color: var(--ink-2); font-size: 13.5px; line-height: 1.72; margin: 8px 0 0;
  max-width: 820px;
}
.ph-actions { display: flex; align-items: center; gap: 10px; flex-shrink: 0; padding-bottom: 2px; }
.icon-btn {
  display: grid; place-items: center; width: 30px; height: 30px; border-radius: 8px;
  border: none; background: var(--surface); color: var(--ink-2); cursor: pointer;
  box-shadow: var(--shadow-xs); transition: all .18s var(--ease);
}
.icon-btn:hover { color: var(--brand-ink); background: var(--brand-soft); transform: translateX(-1px); }
@media (max-width: 820px) {
  .ph { flex-direction: column; align-items: flex-start; gap: 14px; }
  .ph-title { font-size: 23px; }
}
</style>
