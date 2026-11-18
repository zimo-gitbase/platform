<template>
  <div class="ph">
    <div class="ph-main">
      <div class="ph-crumb">{{ crumb }}</div>
      <h1 class="ph-title">{{ title }}</h1>
      <div class="ph-sub" v-if="sub">{{ sub }}</div>
    </div>
    <div class="ph-actions"><slot /></div>
  </div>
</template>
<script setup lang="ts">
defineProps<{ title: string; sub?: string; crumb?: string }>()
</script>
<style scoped>
.ph { display: flex; justify-content: space-between; align-items: flex-end; margin-bottom: 18px; gap: 16px; }
.ph-crumb { font-size: 12px; color: #80868b; letter-spacing: .4px; margin-bottom: 2px; }
.ph-title { font-size: 24px; font-weight: 500; margin: 0; color: #202124; }
.ph-sub { color: #5f6368; font-size: 13.5px; margin-top: 5px; line-height: 1.6; max-width: 760px; }
.ph-actions { display: flex; gap: 8px; flex-shrink: 0; }
</style>
