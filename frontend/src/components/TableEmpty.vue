<template>
  <div class="tempty">
    <span class="tempty-icon"><el-icon><Files /></el-icon></span>
    <div class="tempty-title">{{ title || t('common.emptyTitle') }}</div>
    <div v-if="sub" class="tempty-sub">{{ sub }}</div>
  </div>
</template>

<script setup lang="ts">
import { Files } from '@element-plus/icons-vue'
import { t } from '../i18n'

defineProps<{ title?: string, sub?: string }>()
</script>

<style scoped>
.tempty { display: flex; flex-direction: column; align-items: center; gap: 4px; padding: 30px 16px 34px; }
.tempty-icon {
  width: 44px; height: 44px; border-radius: 14px; display: grid; place-items: center;
  margin-bottom: 6px; background: var(--fill-2); color: var(--ink-3); font-size: 20px;
  box-shadow: inset 0 0 0 1px var(--line-soft);
}
.tempty-title { font-size: 13px; font-weight: 600; color: var(--ink-2); }
.tempty-sub { font-size: 12px; color: var(--ink-3); line-height: 1.6; max-width: 320px; text-align: center; }
</style>
