<template>
  <section class="start" aria-labelledby="start-title" data-testid="tm-start">
    <div class="start-body">
      <div class="intro">
        <div class="lead"><el-icon><Compass /></el-icon>{{ pages ? '继续整理需求' : '建议从这里开始' }}</div>
        <h2 id="start-title">{{ pages ? '从页面操作中挑选需求' : '先走一遍产品的核心流程' }}</h2>
        <p v-if="pages">项目已有 {{ pages }} 个页面模块。打开浏览器，接入已有会话或重新操作页面，再生成候选需求，逐条核对后保存。</p>
        <p v-else>输入运行地址，或从源码启动预览，根据实际操作整理需求。已有明确的需求，可以直接点右上角的「新建需求」。</p>
        <el-button type="primary" data-testid="tm-browser-workspace" @click="emit('browse')">
          打开被测产品浏览器<el-icon class="el-icon--right"><Right /></el-icon>
        </el-button>
      </div>
      <ol class="steps" aria-label="建议测试顺序">
        <li v-for="(step, index) in steps" :key="step.title" :aria-current="index === 0 ? 'step' : undefined">
          <span class="num" aria-hidden="true">{{ index + 1 }}</span>
          <div><b>{{ step.title }}</b><span>{{ step.detail }}</span></div>
        </li>
      </ol>
    </div>
    <div v-if="!hasModules" class="module-option">
      <el-icon><Folder /></el-icon>
      <span>业务模块可以稍后按页面整理，也可以</span>
      <el-button link data-testid="tm-add-module-btn" @click="emit('add-module')">手动新建模块</el-button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { Compass, Folder, Right } from '@element-plus/icons-vue'

defineProps<{ pages: number; hasModules: boolean }>()
const emit = defineEmits<{ (event: 'browse' | 'add-module'): void }>()
const steps = [
  { title: '探索产品', detail: '记录关键操作，整理页面模块' },
  { title: '核对需求', detail: '对照证据，明确业务规则和验收标准' },
  { title: '编写用例', detail: '为需求补充正常、异常和边界场景' },
  { title: '执行测试', detail: '在测试计划中运行用例，跟踪缺陷' },
]
</script>

<style scoped>
.start {
  container-type: inline-size;
  min-width: 0;
  border-radius: var(--r-lg);
  border: 1px solid var(--line);
  background: linear-gradient(115deg, var(--brand-soft), transparent 60%), var(--surface-2);
}
.start-body {
  display: grid;
  grid-template-columns: minmax(0, 1.2fr) minmax(300px, 1fr);
  gap: 5cqw;
  align-items: center;
  padding: clamp(28px, 4cqw, 54px) 5cqw;
}
.lead, .module-option { display: flex; align-items: center; gap: 7px; }
.lead { color: var(--brand-ink); font-size: 13px; font-weight: 600; }
.lead .el-icon { font-size: 18px; }
.intro h2 { font-size: clamp(21px, 2.15cqw, 28px); line-height: 1.4; margin: 12px 0 10px; }
.intro p { color: var(--ink-2); line-height: 1.85; font-size: 14px; max-width: 29em; margin: 0 0 23px; }
.steps { list-style: none; margin: 0; padding: 0; }
.steps li { display: flex; gap: 14px; position: relative; line-height: 1.6; }
.steps li:not(:last-child) { padding-bottom: 18px; }
.steps li:not(:last-child)::before {
  position: absolute;
  top: 32px;
  bottom: 4px;
  left: 13.5px;
  width: 1px;
  background: var(--line-strong);
  content: '';
}
.num {
  display: grid;
  place-items: center;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  border: 1px solid var(--line-strong);
  color: var(--ink-2);
  font-size: 13px;
  font-weight: 650;
  flex-shrink: 0;
}
.steps [aria-current] .num {
  background: var(--brand-soft);
  border-color: var(--brand);
  box-shadow: 0 0 0 4px var(--brand-soft);
}
.steps b { display: block; font-size: 14px; }
.steps [aria-current] .num, .steps [aria-current] b { color: var(--brand-ink); }
.steps div span, .module-option { font-size: 13px; color: var(--ink-2); }
.module-option { margin: 0 5cqw; padding: 16px 0; border-top: 1px solid var(--line); flex-wrap: wrap; }
.module-option .el-button { font-size: inherit; }
@container (max-width: 675px) {
  .start-body { grid-template-columns: minmax(0, 1fr); gap: 26px; }
  .intro p { max-width: none; margin-bottom: 16px; }
  .steps li:not(:last-child) { padding-bottom: 12px; }
}
</style>
