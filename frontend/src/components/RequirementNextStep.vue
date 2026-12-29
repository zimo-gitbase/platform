<template>
  <section class="next" data-testid="tm-next" :data-action="item.action" aria-label="项目下一步建议">
    <div class="message" aria-live="polite">
      <ol class="path" aria-label="建议测试顺序">
        <li v-for="(step, i) in steps" :key="step.title" :aria-current="i + 1 === item.step ? 'step' : undefined">
          <el-icon v-if="i" aria-hidden="true"><ArrowRight /></el-icon>
          <span>{{ i + 1 }}</span>{{ step.title }}
        </li>
      </ol>
      <p>{{ item.reason }}</p>
    </div>
    <div class="actions">
      <el-select-v2
        v-if="targets.length > 1"
        class="target"
        data-testid="tm-next-target"
        :model-value="target?.id"
        :options="targets"
        filterable
        :aria-label="'选择要处理的' + (isCase ? '用例' : '需求')"
        placeholder="输入编号或标题筛选"
        @change="selected = $event"
      />
      <span v-else-if="target" class="target-name" :title="target.title">{{ target.code }} · {{ target.title }}</span>
      <el-button type="primary" data-testid="tm-next-action" :disabled="disabled" @click="emit('go', item.action, target?.id)">
        {{ item.label }}<el-icon class="el-icon--right"><Right /></el-icon>
      </el-button>
    </div>
  </section>
</template>

<script setup lang="ts">
import { computed, ref, watch } from 'vue'
import { ArrowRight, Right } from '@element-plus/icons-vue'
import { steps, type Recommendation } from '../requirementProgress'

const props = defineProps<{ item: Recommendation; disabled: boolean }>()
const emit = defineEmits<{ (e: 'go', action: Recommendation['action'], id?: number): void }>()
const selected = ref<number>()
const isCase = computed(() => ['script', 'platform'].includes(props.item.action))
const targets = computed(() => props.item.targets.map(row => ({ label: row.code + ' · ' + row.title, value: row.id })))
const target = computed(() => props.item.targets.find(row => row.id === selected.value) ?? props.item.targets[0])
watch(() => props.item.action, () => { selected.value = undefined })
</script>

<style scoped>
.next {
  display: flex;
  align-items: center;
  justify-content: space-between;
  flex-wrap: wrap;
  gap: 12px 20px;
  margin-bottom: 14px;
  padding: 14px 18px;
  border: 1px solid var(--line);
  border-radius: var(--r-md);
  background: linear-gradient(105deg, var(--brand-soft), transparent 60%), var(--surface-2);
}
.message { flex: 1 1 470px; min-width: 0; }
.path, .path li, .actions { display: flex; align-items: center; }
.path { list-style: none; flex-wrap: wrap; padding: 0; margin: 0; gap: 8px; }
.path li { gap: 6px; font-size: 13px; color: var(--ink-2); }
.path .el-icon { color: var(--ink-3); font-size: 11px; margin-right: 3px; }
.path span {
  border: 1px solid var(--line-strong);
  border-radius: 50%;
  font-size: 12px;
  width: 21px;
  line-height: 19px;
  text-align: center;
}
.path [aria-current] { font-weight: 700; color: var(--brand-ink); }
.path [aria-current] span { border-color: var(--brand); background: var(--brand-soft); }
.message p { font-size: 13px; line-height: 1.55; color: var(--ink-2); margin: 7px 0 0; }
.actions { gap: 12px; flex-wrap: wrap; min-width: 0; max-width: 100%; }
.target, .target-name { width: 248px; max-width: 100%; }
.target-name { text-align: right; font-size: 13px; color: var(--ink-2); overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
</style>
