<template>
  <div class="prd-reader" data-testid="prd-reader">
    <aside v-if="toc.length && mode === 'rendered'" class="prd-toc">
      <div class="prd-toc-title">文档目录</div>
      <button
        v-for="item in toc"
        :key="item.id"
        type="button"
        class="prd-toc-item"
        :class="[`lvl-${item.level}`, { on: activeId === item.id }]"
        @click="scrollToHeading(item.id)"
      >
        {{ item.text }}
      </button>
    </aside>

    <div ref="bodyRef" class="prd-body-wrap">
      <div v-if="showModeSwitch" class="prd-inline-bar">
        <el-radio-group v-model="mode" size="small">
          <el-radio-button value="rendered">排版预览</el-radio-button>
          <el-radio-button value="raw">Markdown 原文</el-radio-button>
        </el-radio-group>
        <span class="prd-meta">{{ contentLength }} 字</span>
      </div>

      <div v-if="!content?.trim()" class="prd-empty">
        暂无 PRD 内容，请先执行一次「双源挖掘 PRD」或选择包含正文的文档。
      </div>
      <div v-else-if="mode === 'rendered'" class="prd-prose" v-html="sanitizedHtml"></div>
      <pre v-else class="prd-raw">{{ content }}</pre>
    </div>
  </div>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from 'vue'
import { marked } from 'marked'
import DOMPurify from 'dompurify'
import mermaid from 'mermaid'

const props = withDefaults(
  defineProps<{
    content: string
    showModeSwitch?: boolean
    defaultMode?: 'rendered' | 'raw'
  }>(),
  {
    showModeSwitch: true,
    defaultMode: 'rendered',
  },
)

interface TocItem {
  id: string
  level: number
  text: string
}

const mode = ref<'rendered' | 'raw'>(props.defaultMode)
const bodyRef = ref<HTMLElement | null>(null)
const activeId = ref('')
const toc = ref<TocItem[]>([])
const sanitizedHtml = ref('')
const contentLength = computed(() => (props.content || '').length)

let mermaidInitialized = false
function ensureMermaid() {
  if (mermaidInitialized) return
  mermaid.initialize({
    startOnLoad: false,
    securityLevel: 'strict',
    theme: 'dark',
    themeVariables: {
      primaryColor: '#134e4a',
      primaryTextColor: '#e2f5ec',
      primaryBorderColor: '#10b981',
      lineColor: '#34d399',
      secondaryColor: '#0f2922',
      tertiaryColor: '#0b1714',
      background: '#0d1513',
      mainBkg: '#11221d',
      nodeBorder: '#10b981',
      textColor: '#d9ede4',
    },
  })
  mermaidInitialized = true
}

let renderSeq = 0

async function buildHtmlAndDiagrams() {
  const seq = ++renderSeq
  const raw = String(props.content || '')
  if (!raw.trim()) {
    sanitizedHtml.value = ''
    toc.value = []
    return
  }

  const parsed = marked.parse(raw, { gfm: true, breaks: true })
  const html = typeof parsed === 'string' ? parsed : ''
  const clean = DOMPurify.sanitize(html, {
    USE_PROFILES: { html: true, svg: true, svgFilters: true },
  })

  // 在离线 DOM 中给标题注入唯一锚点 ID 并提取目录树
  const tpl = document.createElement('div')
  tpl.innerHTML = clean
  const headings: TocItem[] = []
  tpl.querySelectorAll('h1, h2, h3').forEach((el, idx) => {
    const text = (el.textContent || '').trim()
    if (!text) return
    const id = `prd-sec-${idx}`
    el.setAttribute('id', id)
    if (el.tagName === 'H2' || el.tagName === 'H3') {
      headings.push({ id, level: el.tagName === 'H2' ? 2 : 3, text })
    }
  })

  // 把 mermaid 代码块标记为待渲染占位容器
  const mermaidBlocks: Array<{ id: string; code: string }> = []
  tpl.querySelectorAll('pre > code.language-mermaid').forEach((codeEl, idx) => {
    const code = (codeEl.textContent || '').trim()
    const pre = codeEl.parentElement
    if (!pre || !code) return
    const wrap = document.createElement('div')
    const mid = `prd-mmd-${seq}-${idx}`
    wrap.className = 'prd-mermaid-box'
    wrap.setAttribute('data-mermaid-id', mid)
    wrap.textContent = code
    pre.replaceWith(wrap)
    mermaidBlocks.push({ id: mid, code })
  })

  sanitizedHtml.value = tpl.innerHTML
  toc.value = headings
  if (headings.length && !activeId.value) {
    activeId.value = headings[0].id
  }

  await nextTick()
  if (seq !== renderSeq || mode.value !== 'rendered' || !bodyRef.value || !mermaidBlocks.length) {
    return
  }

  ensureMermaid()
  for (const blk of mermaidBlocks) {
    const body = bodyRef.value
    if (seq !== renderSeq || mode.value !== 'rendered' || !body?.isConnected) return
    const holder = body.querySelector(`[data-mermaid-id="${blk.id}"]`)
    if (!holder) continue
    try {
      const { svg } = await mermaid.render(`${blk.id}-svg`, blk.code)
      if (seq !== renderSeq || mode.value !== 'rendered' || !holder.isConnected) return
      holder.innerHTML = DOMPurify.sanitize(svg, { USE_PROFILES: { svg: true, svgFilters: true, html: true } })
      holder.classList.add('rendered')
    } catch {
      // 语法失败时保留可读代码块，不崩页面
      if (seq === renderSeq && holder.isConnected) holder.classList.add('fallback')
    }
  }
}

function scrollToHeading(id: string) {
  activeId.value = id
  const wrap = bodyRef.value
  const el = wrap?.querySelector(`#${id}`) as HTMLElement | null
  if (wrap && el) {
    wrap.scrollTo({ top: Math.max(0, el.offsetTop - 12), behavior: 'auto' })
  }
}

watch(() => props.content, () => { buildHtmlAndDiagrams() }, { immediate: true })
watch(mode, (m) => { if (m === 'rendered') buildHtmlAndDiagrams(); else renderSeq++ })
onBeforeUnmount(() => { renderSeq++ })
</script>

<style scoped>
.prd-reader {
  display: grid;
  grid-template-columns: 224px minmax(0, 1fr);
  gap: 16px;
  flex: 1;
  min-height: 0;
  height: 100%;
  overflow: hidden;
  align-items: stretch;
}
.prd-reader:not(:has(.prd-toc)) {
  grid-template-columns: minmax(0, 1fr);
}

.prd-toc {
  height: 100%;
  min-height: 0;
  overflow-y: auto;
  padding: 12px 10px;
  border-radius: 12px;
  background: var(--surface-2, rgba(255, 255, 255, 0.03));
  border: 1px solid var(--line-soft, rgba(255, 255, 255, 0.08));
  display: flex;
  flex-direction: column;
  gap: 2px;
  box-sizing: border-box;
}
.prd-toc-title {
  font-size: 11.5px;
  font-weight: 600;
  color: var(--ink-3, #8fa69b);
  padding: 2px 8px 8px;
  letter-spacing: 0.02em;
}
.prd-toc-item {
  border: 0;
  background: transparent;
  color: var(--ink-2, #b8cec4);
  font-size: 12.2px;
  line-height: 1.45;
  text-align: left;
  padding: 5px 8px;
  border-radius: 7px;
  cursor: pointer;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex-shrink: 0;
  transition: background 0.14s ease, color 0.14s ease;
}
.prd-toc-item.lvl-3 {
  padding-left: 18px;
  font-size: 11.8px;
  color: var(--ink-3, #8fa69b);
}
.prd-toc-item:hover,
.prd-toc-item.on {
  background: var(--brand-soft, rgba(16, 185, 129, 0.14));
  color: var(--brand, #34d399);
}

.prd-body-wrap {
  position: relative;
  min-width: 0;
  min-height: 0;
  height: 100%;
  overflow-y: auto;
  padding: 4px 14px 28px 4px;
  box-sizing: border-box;
}
.prd-inline-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 12px;
}
.prd-meta {
  font-size: 12px;
  color: var(--ink-3, #8fa69b);
}
.prd-empty {
  padding: 36px 20px;
  text-align: center;
  border-radius: 12px;
  background: var(--surface-2, rgba(255, 255, 255, 0.03));
  color: var(--ink-3, #8fa69b);
  font-size: 13px;
}
.prd-raw {
  margin: 0;
  padding: 16px;
  border-radius: 12px;
  background: #0d1614;
  color: #cfe3da;
  font-size: 12.2px;
  line-height: 1.65;
  white-space: pre-wrap;
  word-break: break-word;
  font-family: ui-monospace, Menlo, Consolas, monospace;
  border: 1px solid var(--line-soft, rgba(255, 255, 255, 0.08));
}

.prd-prose {
  color: var(--ink, #e5f3ec);
  font-size: 13.8px;
  line-height: 1.78;
}
.prd-prose :deep(h1) {
  font-size: 22px;
  font-weight: 700;
  margin: 4px 0 16px;
  padding-bottom: 10px;
  border-bottom: 1px solid var(--line, rgba(255, 255, 255, 0.12));
  color: var(--ink, #f2fbf7);
}
.prd-prose :deep(h2) {
  font-size: 17px;
  font-weight: 650;
  margin: 26px 0 10px;
  padding-left: 10px;
  border-left: 3px solid var(--brand, #10b981);
  color: var(--ink, #ecfaf3);
  scroll-margin-top: 12px;
}
.prd-prose :deep(h3) {
  font-size: 15px;
  font-weight: 650;
  margin: 20px 0 8px;
  padding: 6px 10px;
  border-radius: 8px;
  background: var(--surface-2, rgba(255, 255, 255, 0.04));
  color: var(--brand, #34d399);
  scroll-margin-top: 12px;
}
.prd-prose :deep(h4) {
  font-size: 14px;
  font-weight: 650;
  margin: 16px 0 6px;
  color: var(--ink, #e6f5ee);
}
.prd-prose :deep(p) {
  margin: 8px 0;
  color: var(--ink-2, #c7ded3);
}
.prd-prose :deep(ul),
.prd-prose :deep(ol) {
  margin: 6px 0 10px;
  padding-left: 22px;
  color: var(--ink-2, #c7ded3);
}
.prd-prose :deep(li) {
  margin: 3px 0;
}
.prd-prose :deep(blockquote) {
  margin: 12px 0;
  padding: 10px 14px;
  border-left: 3px solid var(--brand, #10b981);
  background: var(--brand-soft, rgba(16, 185, 129, 0.09));
  border-radius: 0 8px 8px 0;
  color: var(--ink-2, #c5ded3);
  font-size: 13px;
}
.prd-prose :deep(code) {
  padding: 1px 5px;
  border-radius: 5px;
  background: rgba(16, 185, 129, 0.12);
  color: #6ee7b7;
  font-size: 12.2px;
  font-family: ui-monospace, Menlo, Consolas, monospace;
}
.prd-prose :deep(table) {
  width: 100%;
  border-collapse: collapse;
  margin: 12px 0 16px;
  font-size: 12.6px;
  border-radius: 10px;
  overflow: hidden;
  border: 1px solid var(--line-soft, rgba(255, 255, 255, 0.1));
}
.prd-prose :deep(th) {
  background: var(--surface-2, rgba(255, 255, 255, 0.06));
  color: var(--ink, #e5f3ec);
  font-weight: 600;
  text-align: left;
  padding: 8px 10px;
  border-bottom: 1px solid var(--line, rgba(255, 255, 255, 0.12));
}
.prd-prose :deep(td) {
  padding: 7px 10px;
  color: var(--ink-2, #c0d8cd);
  border-bottom: 1px solid var(--line-soft, rgba(255, 255, 255, 0.06));
  vertical-align: top;
}
.prd-prose :deep(tr:last-child td) {
  border-bottom: 0;
}
.prd-prose :deep(.prd-mermaid-box) {
  margin: 14px 0;
  padding: 14px;
  border-radius: 12px;
  background: #0d1614;
  border: 1px solid var(--line-soft, rgba(255, 255, 255, 0.08));
  overflow-x: auto;
  text-align: center;
}
.prd-prose :deep(.prd-mermaid-box.fallback) {
  text-align: left;
  white-space: pre-wrap;
  font-family: ui-monospace, Menlo, Consolas, monospace;
  font-size: 12px;
  color: #a9c7b9;
}
.prd-prose :deep(.prd-mermaid-box svg) {
  max-width: 100%;
  height: auto;
}
@media (max-width: 900px) {
  .prd-reader {
    grid-template-columns: minmax(0, 1fr);
  }
  .prd-toc {
    position: static;
    max-height: 200px;
  }
}
</style>
