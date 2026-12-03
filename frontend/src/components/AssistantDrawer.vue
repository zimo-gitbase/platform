<template>
  <el-drawer v-model="open" :with-header="false" size="440px" :append-to-body="true" class="ai-drawer">
    <div class="ai-shell">
      <header class="ai-head">
        <div class="ai-id">
          <div class="ai-orb"><el-icon :size="17"><MagicStick /></el-icon></div>
          <div>
            <div class="ai-name">AI 助手</div>
            <div class="ai-sub">只读 · 基于当前项目数据</div>
          </div>
        </div>
        <button class="x" @click="open = false" title="关闭"><el-icon><Close /></el-icon></button>
      </header>

      <div class="ctxbar">
        <el-icon class="pin"><FolderOpened /></el-icon>
        <span class="ctxname">{{ projectLabel || '未选择项目' }}</span>
        <span class="ro">只读问答</span>
      </div>

      <div ref="scroller" class="ai-body">
        <template v-if="!messages.length">
          <div class="intro">
            <p>它只依据<b>这个项目</b>的需求、用例、缺陷、执行、安全与性能数据回答，提到的实体都带编号可回查，不会修改任何数据。</p>
          </div>
          <div v-if="!projectId" class="callout plain">
            <el-icon class="ico"><InfoFilled /></el-icon>
            <span>先在左侧选择一个项目，再向助手提问。</span>
          </div>
          <template v-else>
            <div class="sg-title">试试这样问</div>
            <div class="suggest">
              <button v-for="q in suggestions" :key="q" class="sug" @click="ask(q)">
                <span>{{ q }}</span>
                <el-icon class="go"><Right /></el-icon>
              </button>
            </div>
          </template>
        </template>

        <div v-else class="msgs">
          <div v-for="(m, i) in messages" :key="i" :class="['msg', m.role]">
            <div class="who">
              <span v-if="m.role === 'assistant'" class="wavatar"><el-icon><MagicStick /></el-icon></span>
              <span v-else class="wavatar u">你</span>
              {{ m.role === 'user' ? '你' : 'AI 助手' }}
            </div>
            <div class="bubble">{{ m.content }}</div>
          </div>
          <div v-if="loading" class="msg assistant">
            <div class="who"><span class="wavatar"><el-icon><MagicStick /></el-icon></span>AI 助手</div>
            <div class="bubble typing"><i></i><i></i><i></i></div>
          </div>
          <div v-if="err" class="callout danger"><el-icon class="ico"><WarningFilled /></el-icon>{{ err }}</div>
        </div>
      </div>

      <div class="composer">
        <div class="inputwrap">
          <textarea v-model="input" rows="2" placeholder="问点什么，例如：最近失败主要集中在哪些用例？"
                    @keydown.enter.exact.prevent="ask()" />
          <button class="send" :disabled="loading || !input.trim() || !projectId" @click="ask()">
            <el-icon><Promotion /></el-icon>
          </button>
        </div>
        <div class="foot"><span>Enter 发送 · 回答由大模型生成（{{ modelNote }}），关键结论请点开对应实体核对。</span></div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { nextTick, ref, watch } from 'vue'
import { api } from '../api'
import { MagicStick, Close, FolderOpened, InfoFilled, Right, WarningFilled, Promotion } from '@element-plus/icons-vue'

const props = defineProps<{ projectId: number | null, projectLabel: string }>()
const open = defineModel<boolean>({ default: false })
const messages = ref<{ role: string, content: string }[]>([])
const input = ref(''); const loading = ref(false); const err = ref(''); const modelNote = ref('magpie')
const scroller = ref<HTMLElement | null>(null)
const suggestions = [
  '这个项目现在的整体质量状况怎么样？',
  '最近执行失败主要集中在哪些用例？可能是什么原因？',
  '哪些需求还没有用例覆盖？',
  '未关闭的高危缺陷有哪些？先处理哪个，为什么？',
  '最近安全扫描有什么值得注意的问题？',
  '帮我总结一份本周测试报告草稿',
]
watch(() => props.projectId, () => { messages.value = []; err.value = '' })
watch([() => messages.value.length, loading], () => nextTick(() => { if (scroller.value) scroller.value.scrollTop = scroller.value.scrollHeight }))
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
    let content = r.answer
    if (r.tool_trace?.length) content += '\n\n（本次调用了工具：' + r.tool_trace.map((t: any) => t.tool + (t.error ? '×' : '')).join('、') + '）'
    messages.value.push({ role: 'assistant', content })
  } catch (e: any) { err.value = e.message }
  finally { loading.value = false }
}
</script>

<style scoped>
.ai-shell { display: flex; flex-direction: column; height: 100vh; margin: -20px -22px; }
.ai-head { display: flex; align-items: center; justify-content: space-between; padding: 18px 20px 14px; }
.ai-id { display: flex; align-items: center; gap: 10px; }
.ai-orb {
  width: 34px; height: 34px; border-radius: 11px; display: grid; place-items: center; color: #fff;
  background: var(--ai);
  box-shadow: 0 4px 14px -4px color-mix(in srgb, var(--ai) 60%, transparent), inset 0 1px 0 rgba(255,255,255,.35);
}
.ai-name { font-size: 15px; font-weight: 650; letter-spacing: -.01em; }
.ai-sub { font-size: 11.5px; color: var(--ink-3); }
.x { width: 30px; height: 30px; border-radius: 8px; border: none; background: transparent; color: var(--ink-3); cursor: pointer; display: grid; place-items: center; transition: all .16s var(--ease); }
.x:hover { background: var(--surface-2); color: var(--ink); }
.ctxbar {
  display: flex; align-items: center; gap: 8px; margin: 0 20px 12px; padding: 9px 12px;
  border-radius: 10px; background: var(--surface-2); font-size: 12.5px; color: var(--ink-2);
}
.ctxbar .pin { color: var(--ink-3); }
.ctxname { font-weight: 600; color: var(--ink); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; flex: 1; }
.ro { font-size: 11px; color: var(--ink-3); background: var(--surface); border: 1px solid var(--line-soft); padding: 2px 8px; border-radius: 99px; box-shadow: var(--shadow-xs); }
.ai-body { flex: 1; overflow-y: auto; padding: 4px 20px 16px; }
.intro { font-size: 13px; color: var(--ink-2); line-height: 1.75; margin-bottom: 14px; }
.intro b { color: var(--ink); }
.sg-title { font-size: 11.5px; font-weight: 600; color: var(--ink-3); letter-spacing: .03em; margin: 18px 0 8px; }
.suggest { display: flex; flex-direction: column; gap: 8px; }
.sug {
  display: flex; align-items: center; justify-content: space-between; gap: 10px;
  text-align: left; padding: 11px 13px; border-radius: 11px; border: none; cursor: pointer;
  background: var(--surface); box-shadow: var(--shadow-xs); color: var(--ink-2);
  font-size: 13px; line-height: 1.55; font-family: inherit;
  transition: all .18s var(--ease);
}
.sug:hover { background: var(--brand-soft); color: var(--brand-ink); transform: translateX(2px); box-shadow: var(--shadow-sm); }
.sug .go { opacity: 0; transform: translateX(-4px); transition: all .18s var(--ease); flex-shrink: 0; }
.sug:hover .go { opacity: 1; transform: none; }
.msgs { display: flex; flex-direction: column; gap: 14px; }
.msg .who { display: flex; align-items: center; gap: 6px; font-size: 11.5px; color: var(--ink-3); margin-bottom: 5px; }
.wavatar { width: 20px; height: 20px; border-radius: 6px; display: grid; place-items: center; background: var(--ai-soft); color: var(--ai); font-size: 12px; }
.wavatar.u { background: var(--brand-soft); color: var(--brand-ink); font-size: 10px; font-weight: 700; }
.bubble {
  white-space: pre-wrap; word-break: break-word; line-height: 1.78; border-radius: 12px;
  padding: 11px 14px; font-size: 13.5px; animation: fadeUp .3s var(--ease-out) both;
}
.msg.assistant .bubble { background: var(--surface-2); color: var(--ink); }
.msg.user .bubble { background: var(--brand-soft); color: var(--brand-ink); }
.typing { display: flex; gap: 4px; align-items: center; padding: 14px; }
.typing i { width: 6px; height: 6px; border-radius: 50%; background: var(--ink-4); animation: bounce 1.2s infinite; }
.typing i:nth-child(2) { animation-delay: .15s; }
.typing i:nth-child(3) { animation-delay: .3s; }
@keyframes bounce { 0%, 60%, 100% { transform: translateY(0); opacity: .5; } 30% { transform: translateY(-4px); opacity: 1; } }
.composer { padding: 12px 20px 16px; box-shadow: 0 -1px 0 var(--line-soft); background: var(--bg-glass); backdrop-filter: blur(18px); }
.inputwrap {
  display: flex; align-items: flex-end; gap: 8px; padding: 8px 8px 8px 13px;
  border-radius: 12px; background: var(--field-bg);
  box-shadow: inset 0 0 0 1px var(--line), inset 0 1px 0 var(--btn-highlight);
  transition: box-shadow .24s var(--ease), background .24s var(--ease);
}
.inputwrap:hover { background: var(--field-bg-hover); box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brand) 26%, var(--line)), inset 0 1px 0 var(--btn-highlight); }
.inputwrap:focus-within {
  background: var(--field-bg-focus);
  box-shadow: inset 0 0 0 1.5px var(--brand), 0 0 0 4px var(--brand-soft), 0 12px 28px -20px rgba(34, 211, 238, .5);
}
.inputwrap textarea {
  flex: 1; border: none; background: transparent; resize: none; outline: none;
  font-family: inherit; font-size: 13.5px; line-height: 1.6; color: var(--ink); max-height: 120px;
}
.send {
  width: 34px; height: 34px; border-radius: 10px; border: none; cursor: pointer; flex-shrink: 0;
  background: var(--ai); color: #fff; display: grid; place-items: center;
  box-shadow: 0 4px 14px -4px color-mix(in srgb, var(--ai) 60%, transparent); transition: all .18s var(--ease);
}
.send:hover:not(:disabled) { transform: translateY(-1px) scale(1.04); box-shadow: 0 8px 20px -6px color-mix(in srgb, var(--ai) 70%, transparent); }
.send:active:not(:disabled) { transform: scale(.96); }
.send:disabled { opacity: .4; cursor: not-allowed; box-shadow: none; }
.foot { margin-top: 8px; font-size: 11px; color: var(--ink-3); line-height: 1.6; }
</style>
