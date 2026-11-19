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
  gap: 28px; margin-bottom: 24px;
}
.ph-main { min-width: 0; }
.ph-top { display: flex; align-items: center; gap: 8px; margin-bottom: 8px; min-height: 24px; }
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
.ph-actions { display: flex; align-items: center; gap: 8px; flex-shrink: 0; padding-bottom: 3px; }
.icon-btn {
  display: grid; place-items: center; width: 28px; height: 28px; border-radius: 50%;
  border: none; background: rgba(120, 120, 128, .12); color: var(--ink); cursor: pointer;
  transition: background .16s var(--ease), transform .12s var(--ease);
}
.icon-btn:hover { background: rgba(120, 120, 128, .19); }
.icon-btn:active { transform: scale(.94); }
@media (max-width: 820px) {
  .ph { flex-direction: column; align-items: flex-start; gap: 14px; }
  .ph-title { font-size: 26px; }
}
</style>
