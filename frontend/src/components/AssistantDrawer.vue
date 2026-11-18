<template>
  <el-drawer v-model="open" title="🤖 AI 助手" size="430px" :append-to-body="true">
    <div class="ctxbar">
      <span>当前项目：<b>{{ projectLabel || '未选择' }}</b></span>
      <el-tag size="small" type="info">只读问答</el-tag>
    </div>
    <p class="dim" style="line-height:1.7">助手只依据<b>当前项目</b>的需求、用例、缺陷、执行、安全与性能数据回答，提到的实体都带编号可回查；它不会修改任何数据。换项目后对话会自动清空。</p>
    <div v-if="!projectId" class="dim">先在左侧选择一个项目，再向助手提问。</div>
    <template v-else>
      <div v-if="!messages.length" class="suggest">
        <p class="dim">试试问这些：</p>
        <div class="chips">
          <el-tag v-for="q in suggestions" :key="q" class="chip" effect="plain" @click="ask(q)">{{ q }}</el-tag>
        </div>
      </div>
      <div class="msgs">
        <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
          <div class="who">{{ m.role === 'user' ? '你' : '🤖 助手' }}</div>
          <div class="bubble">{{ m.content }}</div>
        </div>
        <p v-if="loading" class="dim">助手正在查当前项目数据并思考…</p>
        <p v-if="err" style="color:#dc2626">{{ err }}</p>
      </div>
      <div class="composer">
        <el-input v-model="input" type="textarea" :rows="3" placeholder="例如：最近失败主要集中在哪些用例？可能是什么原因？"
          @keydown.enter.exact.prevent="ask()" />
        <el-button type="primary" :loading="loading" @click="ask()" style="margin-top:8px;width:100%">发送</el-button>
        <p class="dim" style="margin-top:8px">回答由大模型基于当前项目数据生成（{{ modelNote }}），关键结论请点开对应实体核对。</p>
      </div>
    </template>
  </el-drawer>
</template>
<script setup lang="ts">
import { ref, watch } from 'vue'
import { api } from '../api'
const props = defineProps<{ projectId: number | null, projectLabel: string }>()
const open = defineModel<boolean>({ default: false })
const messages = ref<{ role: string, content: string }[]>([])
const input = ref(''); const loading = ref(false); const err = ref(''); const modelNote = ref('magpie')
const suggestions = [
  '这个项目现在的整体质量状况怎么样？',
  '最近执行失败主要集中在哪些用例？可能是什么原因？',
  '哪些需求还没有用例覆盖？',
  '未关闭的高危缺陷有哪些？先处理哪个，为什么？',
  '最近安全扫描有什么值得注意的问题？',
  '帮我总结一份本周测试报告草稿',
]
watch(() => props.projectId, () => { messages.value = []; err.value = '' })
async function ask(q?: string) {
  const question = (q ?? input.value).trim()
  if (!question || !props.projectId || loading.value) return
  err.value = ''
  const history = messages.value.map(m => ({ role: m.role, content: m.content }))
  messages.value.push({ role: 'user', content: question })
  input.value = ''
  loading.value = true
  try {
    const r = await api.assistantChat({ project_id: props.projectId, question, history })
    if (r.model) modelNote.value = r.model
    messages.value.push({ role: 'assistant', content: r.answer })
  } catch (e: any) { err.value = e.message }
  finally { loading.value = false }
}
</script>
<style scoped>
.ctxbar { display:flex; justify-content:space-between; align-items:center; background:#f5f3ff; border:1px solid #ddd6fe; border-radius:8px; padding:8px 12px; margin-bottom:10px; font-size:13px; }
.suggest .chips { display:flex; flex-wrap:wrap; gap:8px; }
.chip { cursor:pointer; white-space:normal; height:auto; padding:6px 10px; line-height:1.5; }
.msgs { margin-top:14px; display:flex; flex-direction:column; gap:12px; }
.msg .who { font-size:12px; color:#80868b; margin-bottom:3px; }
.msg .bubble { white-space:pre-wrap; word-break:break-word; line-height:1.75; border-radius:10px; padding:9px 12px; font-size:13.5px; }
.msg.user .bubble { background:#e8f0fe; }
.msg.assistant .bubble { background:#f8f9fa; border:1px solid #e8eaed; }
.composer { margin-top:16px; border-top:1px solid #e8eaed; padding-top:12px; }
.dim { color:#80868b; font-size:12.5px; }
</style>
