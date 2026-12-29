<template>
  <el-dropdown trigger="click" placement="bottom-end" :persistent="false" :max-height="'calc(var(--app-vh, 100vh) - 96px)'">
    <el-button data-testid="tm-tools" :loading="opening">
      需求工具<el-icon class="el-icon--right"><ArrowDown /></el-icon>
    </el-button>
    <template #dropdown>
      <el-dropdown-menu class="req-tools" aria-label="需求工具">
        <template v-if="canWrite">
          <li class="tools-group" role="presentation">获取需求 · 按手头的材料任选一种</li>
          <el-dropdown-item v-if="showBrowser" data-testid="tm-browser-workspace" @click="emit('browse')">
            <el-icon><Monitor /></el-icon>
            <span>被测产品浏览器<small>操作真实页面，挑选候选需求后保存</small></span>
          </el-dropdown-item>
          <el-dropdown-item data-testid="tm-dual-mining-btn" @click="emit('mine')">
            <el-icon><Connection /></el-icon>
            <span>双源挖掘 PRD<small>从代码仓库或运行地址整理草稿，审核后入库</small></span>
          </el-dropdown-item>
          <el-dropdown-item data-testid="tm-blackbox-discover-btn" @click="emit('discover')">
            <el-icon><MagicStick /></el-icon>
            <span>黑盒发掘需求<small>复用已采集的页面或接口，预览后确认入库</small></span>
          </el-dropdown-item>
          <el-dropdown-item :disabled="generating || !generationKnown" data-testid="tm-reverse-btn" @click="emit('generate')">
            <el-icon><Cpu /></el-icon>
            <span>从源码生成需求<small>{{ generating ? '正在生成，可在列表上方查看进度' : !generationKnown ? '生成状态未确认，请重新检查' : '用 AI 分析服务器上的源码，完成后直接入库' }}</small></span>
          </el-dropdown-item>
        </template>
        <li class="tools-group" role="presentation">查看成果</li>
        <el-dropdown-item data-testid="tm-preview-prd-btn" @click="emit('preview')">
          <el-icon><Document /></el-icon>
          <span>预览 PRD<small>阅读已有的产品需求文档</small></span>
        </el-dropdown-item>
        <el-dropdown-item data-testid="tm-matrix-btn" @click="emit('matrix')">
          <el-icon><Grid /></el-icon>
          <span>追溯矩阵<small>查看需求、用例与缺陷的关联</small></span>
        </el-dropdown-item>
      </el-dropdown-menu>
    </template>
  </el-dropdown>
</template>

<script setup lang="ts">
import { ArrowDown, Monitor, Connection, MagicStick, Cpu, Document, Grid } from '@element-plus/icons-vue'

defineProps<{ canWrite: boolean; showBrowser: boolean; opening: boolean; generating: boolean; generationKnown: boolean }>()
const emit = defineEmits<{
  (event: 'browse' | 'mine' | 'discover' | 'generate' | 'preview' | 'matrix'): void
}>()
</script>

<style scoped>
.req-tools {
  width: min(336px, calc(100vw / var(--ui-scale, 1) - 40px));
  background: none;
}
.tools-group {
  font-size: 12px;
  color: var(--ink-2);
  padding: 9px 12px 6px;
  list-style: none;
}
.tools-group:not(:first-child) { border-top: 1px solid var(--line); margin-top: 5px; }
.req-tools :deep(.el-dropdown-menu__item) {
  display: flex;
  gap: 11px;
  height: auto;
  line-height: 1.45;
  padding: 9px 12px;
  color: var(--ink);
  font-weight: 600;
  white-space: normal;
}
.req-tools :deep(.el-dropdown-menu__item:focus) { background: var(--brand-soft); }
.req-tools .el-icon { color: var(--brand-ink); font-size: 17px; margin: 0; }
.req-tools small { display: block; margin-top: 2px; color: var(--ink-2); font-size: 12px; font-weight: 400; }
</style>
