<template>
  <aside
    v-if="visible"
    class="master-dock-pane"
    :style="{ width: `${drawerWidth}px` }"
  >
    <div
      class="drawer-resize-handle"
      :class="{ dragging: isResizing }"
      title="向左拖动调整宽度（自动为左侧内容保留最小可用宽度）"
      @mousedown.prevent="startResize"
    />
    <div class="dock-header">
      <span class="dock-title">AI Master · Harness 测试总控</span>
      <button class="dock-close" title="关闭面板" @click="visible = false"><el-icon><Close /></el-icon></button>
    </div>
    <div class="master-chat">
      <div class="chat-toolbar">
        <span class="chat-hint">AI Master · 平台测试总控对话流</span>
        <el-button size="small" text type="primary" @click="resetConversation">清空对话</el-button>
      </div>

      <div ref="chatBoxRef" class="chat-messages">
        <div v-if="!chatItems.length" class="empty-welcome">
          <div class="welcome-badge">AI Master Harness</div>
          <div class="welcome-title">你好，我是 AI Master</div>
          <div class="welcome-desc">告诉我你想测什么，我会一步步探寻项目信息、给出测试方案，并自主调用平台工具执行。</div>
          <div class="quick-row">
            <el-button
              v-for="q in starterPrompts"
              :key="q"
              size="small"
              round
              @click="sendText(q)"
            >{{ q }}</el-button>
          </div>
        </div>

        <div v-if="hiddenHistoryCount > 0 || hasMoreOnServer" class="load-more-bar">
          <button class="load-more-btn" :disabled="loadingMore" @click="loadMoreHistory">
            {{ loadingMore ? "加载中..." : `↑ 加载更早的对话${hiddenHistoryCount > 0 ? `（还有 ${hiddenHistoryCount}${hasMoreOnServer ? "+" : ""} 条）` : ""}` }}
          </button>
        </div>

        <template v-for="(item, idx) in visibleChatItems" :key="idx">
          <!-- 用户消息 -->
          <div v-if="item.kind === 'user'" class="msg-row msg-user">
            <div class="user-pill">{{ item.text }}</div>
          </div>

          <!-- 工具执行步骤卡（类 Antigravity 可折叠步骤 + 成果一键跳转 + 文件一键回滚） -->
          <div v-else-if="item.kind === 'tool'" class="tool-step-card">
            <div class="tool-step-header" @click="item.expanded = !item.expanded">
              <span class="step-icon" :class="item.ok === undefined ? 'running' : item.ok ? 'ok' : 'fail'">
                <el-icon v-if="item.ok === true"><Check /></el-icon>
                <el-icon v-else-if="item.ok === false"><Close /></el-icon>
                <i v-else class="run-dot" />
              </span>
              <span class="step-tool-name">{{ item.tool }}</span>
              <span class="step-summary">{{ item.summary }}</span>
              <el-button
                v-if="item.route"
                size="small"
                type="primary"
                link
                @click.stop="router.push(item.route!)"
              >前往查看 →</el-button>
              <el-button
                v-if="item.snapshotId && !item.rolledBack"
                size="small"
                type="warning"
                link
                @click.stop="rollbackSnapshot(item)"
              >一键回滚</el-button>
              <el-tag v-else-if="item.rolledBack" size="small" type="info">已回滚</el-tag>
              <span class="step-chevron" :class="{ open: item.expanded }"><el-icon><ArrowRight /></el-icon></span>
            </div>
            <pre v-if="item.expanded && item.detail" class="tool-step-detail">{{ item.detail }}</pre>
          </div>

          <!-- AI Master 回复（类 Antigravity 工作汇总折叠卡 + 正文） -->
          <div v-else-if="item.kind === 'assistant'" class="msg-row msg-ai">
            <div class="ai-block">
              <!-- 类 Antigravity Worked for X · N/N steps（完成后默认自动收拢，点击可手动展开） -->
              <div
                v-if="item.elapsedSec || item.planSnapshot?.length || item.thinkingText || item.toolsSnapshot?.length"
                class="work-summary-wrap"
              >
                <div class="work-header" @click="item.workOpen = !item.workOpen">
                  <span class="work-time">Worked for {{ formatDuration(item.elapsedSec) }}</span>
                  <span class="work-chev" :class="{ open: item.workOpen }"><el-icon><ArrowRight /></el-icon></span>
                  <template v-if="item.planSnapshot?.length">
                    <span class="work-ring" />
                    <span class="work-steps-count">
                      {{ item.planSnapshot.filter((s) => s.status === "done").length }}/{{ item.planSnapshot.length }} steps
                    </span>
                  </template>
                </div>

                <div v-if="item.workOpen" class="work-panel">
                  <div v-if="item.planSnapshot?.length" class="work-plan-list">
                    <div v-for="(st, sIdx) in item.planSnapshot" :key="sIdx" class="work-plan-row" :class="st.status">
                      <span class="work-circle" :class="st.status">
                        <el-icon v-if="st.status === 'done'"><Check /></el-icon>
                        <el-icon v-else-if="st.status === 'failed'"><Close /></el-icon>
                        <i v-else-if="st.status === 'in_progress'" class="wc-dot" />
                      </span>
                      <span>{{ st.title }}</span>
                    </div>
                  </div>
                  <div
                    v-if="item.thinkingText || item.toolsSnapshot?.length"
                    class="work-detail-pill"
                    @click="item.thoughtOpen = !item.thoughtOpen"
                  >
                    <span>{{ buildToolsSummaryText(item.toolsSnapshot, item.thinkingText) }}</span>
                    <span class="pill-arrow" :class="{ open: item.thoughtOpen }"><el-icon><ArrowRight /></el-icon></span>
                  </div>
                  <div v-if="item.thoughtOpen && item.thinkingText" class="thought-content">
                    {{ item.thinkingText }}
                  </div>
                </div>
              </div>

              <!-- Markdown 富文本正文 -->
              <div class="md-body" v-html="renderMarkdown(item.text || '')" />

              <!-- 动态语义交互卡片（AI 自主决定单选/多选/表单/组合） -->
              <div v-if="item.uiCard" class="interact-card">
                <div v-if="item.uiCard.title || item.submitted" class="card-title">
                  <span>{{ item.uiCard.title || (item.uiCard.mode === 'multi' ? '可多选' : '请选择') }}</span>
                  <div class="card-badges">
                    <el-tag v-if="item.uiCard.mode === 'multi'" size="small" effect="plain">多选</el-tag>
                    <el-tag v-if="item.submitted" size="small" type="success">已提交</el-tag>
                  </div>
                </div>

                <div v-if="item.uiCard.options?.length" class="option-list">
                  <div
                    v-for="opt in item.uiCard.options"
                    :key="opt"
                    class="option-item"
                    :class="{ active: isOptionSelected(item, opt), disabled: item.submitted || thinking }"
                    @click="!item.submitted && !thinking && toggleOption(item, opt)"
                  >
                    <span
                      :class="[
                        item.uiCard.mode === 'multi' ? 'option-checkbox' : 'option-radio',
                        { checked: isOptionSelected(item, opt) },
                      ]"
                    />
                    <span>{{ opt }}</span>
                  </div>
                  <div
                    v-if="item.uiCard.allow_custom !== false"
                    class="option-item"
                    :class="{ active: isOptionSelected(item, '__custom__'), disabled: item.submitted || thinking }"
                    @click="!item.submitted && !thinking && toggleOption(item, '__custom__')"
                  >
                    <span
                      :class="[
                        item.uiCard.mode === 'multi' ? 'option-checkbox' : 'option-radio',
                        { checked: isOptionSelected(item, '__custom__') },
                      ]"
                    />
                    <span>自定义输入</span>
                  </div>
                </div>

                <el-input
                  v-if="isOptionSelected(item, '__custom__')"
                  v-model="item.customText"
                  size="small"
                  :placeholder="item.uiCard.custom_placeholder || '输入你的自定义内容...'"
                  :disabled="item.submitted || thinking"
                  class="custom-input"
                  @keyup.enter="submitUiCard(item)"
                />

                <div v-if="item.uiCard.fields?.length" class="form-fields" :class="{ 'mt-8': item.uiCard.options?.length }">
                  <div v-for="(field, fIdx) in item.uiCard.fields" :key="fIdx" class="form-field-row">
                    <label class="field-label">{{ field.label }}</label>
                    <el-input
                      v-model="item.formValues![field.label]"
                      size="small"
                      :placeholder="field.placeholder"
                      :disabled="item.submitted || thinking"
                    />
                  </div>
                </div>

                <div class="card-footer">
                  <el-button
                    size="small"
                    type="primary"
                    :disabled="item.submitted || thinking || !canSubmitCard(item)"
                    @click="submitUiCard(item)"
                  >{{ item.uiCard.submit_text || "确认提交" }}</el-button>
                </div>
              </div>
            </div>
          </div>

          <div v-else-if="item.kind === 'system'" class="sys-note">{{ item.text }}</div>
        </template>

        <!-- 实时思考与流式输出区（进行时默认展开，完成后自动收拢） -->
        <div v-if="thinking" class="msg-row msg-ai">
          <div class="ai-block ai-live">
            <div class="work-summary-wrap">
              <div class="work-header" @click="liveWorkOpen = !liveWorkOpen">
                <span class="pulse-dot" />
                <span class="work-time">Working · {{ elapsedDisplay }}s</span>
                <span class="work-chev" :class="{ open: liveWorkOpen }"><el-icon><ArrowRight /></el-icon></span>
                <template v-if="planSteps.length">
                  <span class="work-ring running" />
                  <span class="work-steps-count">
                    {{ planSteps.filter((s) => s.status === "done").length }}/{{ planSteps.length }} steps
                  </span>
                </template>
              </div>
              <div v-if="liveWorkOpen" class="work-panel">
                <div v-if="planSteps.length" class="work-plan-list">
                  <div v-for="(st, sIdx) in planSteps" :key="sIdx" class="work-plan-row" :class="st.status">
                    <span class="work-circle" :class="st.status">
                      {{ st.status === "done" ? "✓" : st.status === "failed" ? "✕" : st.status === "in_progress" ? "●" : "" }}
                    </span>
                    <span>{{ st.title }}</span>
                  </div>
                </div>
                <div class="work-detail-pill">
                  <span>{{ liveStageText }}</span>
                </div>
                <div v-if="streamingThinking" class="thought-content live-thought-scroll">
                  {{ streamingThinking }}
                </div>
              </div>
            </div>
            <div v-if="streamingContent" class="md-body live-md" v-html="renderMarkdown(streamingContent)" />
          </div>
        </div>
      </div>

      <el-alert
        v-if="pendingAuth"
        type="warning"
        show-icon
        :closable="false"
        class="auth-card"
        title="高危操作授权请求"
      >
        <p><strong>操作：</strong>{{ pendingAuth.operation }}</p>
        <p><strong>潜在影响：</strong>{{ pendingAuth.impact }}</p>
        <p><strong>不授权后果：</strong>{{ pendingAuth.consequence_if_denied }}</p>
        <pre v-if="pendingAuth.diff_preview" class="diff-preview">{{ pendingAuth.diff_preview }}</pre>
        <div class="auth-actions">
          <el-button size="small" type="danger" @click="sendAuth('grant_all')">本次会话全权授权</el-button>
          <el-button size="small" type="primary" @click="sendAuth('approve_step')">仅确认本步</el-button>
          <el-button size="small" @click="sendAuth('deny')">拒绝</el-button>
        </div>
      </el-alert>

      <div class="composer-box">
        <el-input
          v-model="inputText"
          type="textarea"
          :autosize="{ minRows: 3, maxRows: 6 }"
          placeholder="给 AI Master 发消息…（Enter 发送，Shift+Enter 换行）"
          :disabled="thinking"
          @keydown.enter.exact.prevent="handleSend"
        />
        <div class="composer-actions">
          <el-button v-if="thinking && sessionId" size="small" type="danger" plain @click="cancelCurrentSession">中止</el-button>
          <el-button size="small" type="primary" :loading="thinking" @click="handleSend">发送</el-button>
        </div>
      </div>
    </div>
  </aside>
</template>

<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, ref, watch } from "vue";
import { useRoute, useRouter } from "vue-router";
import { getToken } from "../api";

interface FormField {
  label: string;
  placeholder: string;
}

interface UiCard {
  title?: string;
  mode: "single" | "multi" | "form" | "mixed";
  options?: string[];
  allow_custom?: boolean;
  custom_placeholder?: string;
  fields?: FormField[];
  submit_text?: string;
}

interface ChatItem {
  kind: "user" | "assistant" | "tool" | "system";
  text?: string;
  thinkingText?: string;
  thoughtOpen?: boolean;
  workOpen?: boolean;
  planSnapshot?: Array<{ title: string; status: string }>;
  toolsSnapshot?: string[];
  elapsedSec?: string;
  uiCard?: UiCard | null;
  selectedOptions?: string[];
  customText?: string;
  formValues?: Record<string, string>;
  submitted?: boolean;
  tool?: string;
  summary?: string;
  detail?: string;
  route?: string;
  snapshotId?: string;
  rolledBack?: boolean;
  expanded?: boolean;
  ok?: boolean;
}

const props = defineProps<{ projectId: number }>();
const visible = defineModel<boolean>("visible", { default: false });
const router = useRouter();
const route = useRoute();

const starterPrompts = [
  "给我测一个项目",
  "查看当前项目最近一次报告和缺陷",
  "帮我制定全流程测试方案",
];

function calcMaxDrawerWidth(): number {
  if (typeof window === "undefined") return 560;
  const sideEl = document.querySelector(".side") as HTMLElement | null;
  const sideW = sideEl ? sideEl.offsetWidth : 240;
  // 严格保证左侧主内容区（.body）至少保留 720px 正常显示宽度
  return Math.max(360, window.innerWidth - (sideW + 720));
}

const inputText = ref("");
const drawerWidth = ref(
  Math.max(
    360,
    Math.min(
      Math.round((typeof window !== "undefined" ? window.innerWidth : 1440) * 0.4),
      calcMaxDrawerWidth(),
    ),
  ),
);
const isResizing = ref(false);
const thinking = ref(false);
const liveStageText = ref("正在连接 AI Master...");
const streamingThinking = ref("");
const streamingContent = ref("");
const elapsedMs = ref(0);
const elapsedDisplay = computed(() => (elapsedMs.value / 1000).toFixed(1));

const sessionId = ref("");
const chatItems = ref<ChatItem[]>([]);
const visibleCount = ref(12);
const historyStartIndex = ref(0);
const hasMoreOnServer = ref(false);
const loadingMore = ref(false);
const hiddenHistoryCount = computed(() => Math.max(0, chatItems.value.length - visibleCount.value));
const visibleChatItems = computed(() =>
  hiddenHistoryCount.value > 0 ? chatItems.value.slice(hiddenHistoryCount.value) : chatItems.value,
);
const planSteps = ref<Array<{ title: string; status: string }>>([]);
const liveWorkOpen = ref(true);
const turnToolsUsed = ref<string[]>([]);
const pendingAuth = ref<any>(null);
const chatBoxRef = ref<HTMLElement | null>(null);
let es: EventSource | null = null;
let timerHandle: number | null = null;
let turnStartTs = 0;

function escapeHtml(raw: string): string {
  return raw
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function renderInline(line: string): string {
  let s = escapeHtml(line);
  s = s.replace(/`([^`]+)`/g, '<code class="md-inline-code">$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/\*([^*]+)\*/g, "<em>$1</em>");
  return s;
}

function renderMarkdown(raw: string): string {
  if (!raw) return "";
  // 隐藏流式输出末尾尚未闭合的 [CARD: / [OPTIONS: / [FORM: 标签
  const cleaned = raw.replace(/\[(CARD|OPTIONS|FORM):[\s\S]*$/i, "").trimEnd();
  const lines = cleaned.split("\n");
  const html: string[] = [];
  let inCode = false;
  let codeLines: string[] = [];
  let inList = false;
  let tableRows: string[][] = [];

  const closeList = () => {
    if (inList) {
      html.push("</ul>");
      inList = false;
    }
  };

  const isSepRow = (cells: string[]) =>
    cells.length > 0 && cells.every((c) => /^:?-{2,}:?$/.test(c.trim()));

  const flushTable = () => {
    if (!tableRows.length) return;
    const rows = tableRows;
    tableRows = [];
    if (rows.length >= 2 && isSepRow(rows[1])) {
      const head = rows[0].map((c) => `<th>${renderInline(c.trim())}</th>`).join("");
      const body = rows
        .slice(2)
        .map((r) => `<tr>${r.map((c) => `<td>${renderInline(c.trim())}</td>`).join("")}</tr>`)
        .join("");
      html.push(`<div class="md-table-wrap"><table class="md-table"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`);
    } else {
      for (const r of rows) {
        html.push(`<p class="md-p">${renderInline("| " + r.join(" | ") + " |")}</p>`);
      }
    }
  };

  for (const line of lines) {
    if (line.trim().startsWith("```")) {
      closeList();
      flushTable();
      if (!inCode) {
        inCode = true;
        codeLines = [];
      } else {
        html.push(`<pre class="md-code-block"><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
        inCode = false;
      }
      continue;
    }
    if (inCode) {
      codeLines.push(line);
      continue;
    }
    const trimmed = line.trim();
    if (!trimmed) {
      closeList();
      continue;
    }
    if (trimmed.includes("|") && (trimmed.startsWith("|") || trimmed.endsWith("|") || /^[^|]+\|[^|]+/.test(trimmed))) {
      const inner = trimmed.replace(/^\|/, "").replace(/\|$/, "");
      const cells = inner.split("|");
      if (cells.length >= 2) {
        closeList();
        tableRows.push(cells);
        continue;
      }
    }
    flushTable();
    if (/^---+$/.test(trimmed)) {
      closeList();
      html.push('<hr class="md-hr" />');
      continue;
    }
    const hMatch = trimmed.match(/^(#{1,3})\s+(.*)$/);
    if (hMatch) {
      closeList();
      const lvl = hMatch[1].length;
      html.push(`<h${lvl + 2} class="md-h">${renderInline(hMatch[2])}</h${lvl + 2}>`);
      continue;
    }
    const bqMatch = trimmed.match(/^>\s?(.*)$/);
    if (bqMatch) {
      closeList();
      html.push(`<blockquote class="md-quote">${renderInline(bqMatch[1])}</blockquote>`);
      continue;
    }
    const liMatch = trimmed.match(/^(?:[-*•]|\d+\.)\s+(.*)$/);
    if (liMatch) {
      if (!inList) {
        html.push('<ul class="md-list">');
        inList = true;
      }
      html.push(`<li>${renderInline(liMatch[1])}</li>`);
      continue;
    }
    closeList();
    html.push(`<p class="md-p">${renderInline(trimmed)}</p>`);
  }
  closeList();
  flushTable();
  if (inCode && codeLines.length) {
    html.push(`<pre class="md-code-block"><code>${escapeHtml(codeLines.join("\n"))}</code></pre>`);
  }
  return html.join("");
}

function formatDuration(secStr?: string): string {
  const s = Number(secStr || 0);
  if (!Number.isFinite(s) || s <= 0) return "0s";
  if (s >= 60) {
    const m = Math.floor(s / 60);
    const rem = Math.round(s % 60);
    return rem > 0 ? `${m}m ${rem}s` : `${m}m`;
  }
  return `${s.toFixed(1)}s`;
}

function buildToolsSummaryText(tools?: string[], thinkingText?: string): string {
  if (tools && tools.length) {
    const uniq = Array.from(new Set(tools));
    return `调用工具：${uniq.slice(0, 3).join(", ")}${uniq.length > 3 ? ` 等 ${uniq.length} 项` : ""}`;
  }
  if (thinkingText) return "查看思考推理过程";
  return "查看执行详情";
}

function startTurnTimer(stage = "正在连接 AI Master...") {
  stopTurnTimer();
  turnStartTs = Date.now();
  elapsedMs.value = 0;
  liveWorkOpen.value = true;
  turnToolsUsed.value = [];
  liveStageText.value = stage;
  streamingThinking.value = "";
  streamingContent.value = "";
  thinking.value = true;
  timerHandle = window.setInterval(() => {
    elapsedMs.value = Date.now() - turnStartTs;
  }, 100);
}

function stopTurnTimer(): string {
  const finalSec = (elapsedMs.value / 1000).toFixed(1);
  if (timerHandle !== null) {
    window.clearInterval(timerHandle);
    timerHandle = null;
  }
  thinking.value = false;
  return finalSec;
}

function onResizeMove(e: MouseEvent) {
  if (!isResizing.value) return;
  const maxW = calcMaxDrawerWidth();
  const nextW = Math.round(window.innerWidth - e.clientX);
  drawerWidth.value = Math.max(360, Math.min(nextW, maxW));
}

function stopResize() {
  if (!isResizing.value) return;
  isResizing.value = false;
  document.body.style.userSelect = "";
  window.removeEventListener("mousemove", onResizeMove);
  window.removeEventListener("mouseup", stopResize);
}

function startResize() {
  isResizing.value = true;
  document.body.style.userSelect = "none";
  window.addEventListener("mousemove", onResizeMove);
  window.addEventListener("mouseup", stopResize);
}

onBeforeUnmount(() => {
  stopResize();
  stopTurnTimer();
  es?.close();
});

function authHeaders(): Record<string, string> {
  const token = getToken();
  return token
    ? { "Content-Type": "application/json", Authorization: `Bearer ${token}` }
    : { "Content-Type": "application/json" };
}

function scrollToBottom() {
  nextTick(() => {
    if (chatBoxRef.value) {
      chatBoxRef.value.scrollTop = chatBoxRef.value.scrollHeight;
    }
  });
}

function buildAssistantItem(
  payload: any,
  thinkingText?: string,
  elapsedSec?: string,
  planSnap?: Array<{ title: string; status: string }>,
  toolsSnap?: string[],
): ChatItem {
  let uiCard: UiCard | null = payload.ui_card || null;
  if (!uiCard) {
    const opts: string[] = Array.isArray(payload.quick_replies) ? payload.quick_replies : [];
    const fields: FormField[] = Array.isArray(payload.form_fields) ? payload.form_fields : [];
    if (opts.length || fields.length) {
      uiCard = {
        title: fields.length && !opts.length ? "请补充以下信息" : "请选择或自定义输入",
        mode: opts.length && fields.length ? "mixed" : fields.length ? "form" : "single",
        options: opts,
        allow_custom: opts.length > 0,
        fields,
        submit_text: "确认提交",
      };
    }
  }
  const formValues: Record<string, string> = {};
  for (const f of uiCard?.fields || []) formValues[f.label] = "";
  return {
    kind: "assistant",
    text: payload.message || "",
    thinkingText,
    thoughtOpen: false,
    workOpen: false,
    planSnapshot: planSnap?.length ? planSnap.map((s) => ({ ...s })) : undefined,
    toolsSnapshot: toolsSnap?.length ? [...toolsSnap] : undefined,
    elapsedSec,
    uiCard,
    selectedOptions: [],
    customText: "",
    formValues,
    submitted: false,
  };
}

function eventsToChatItems(evs: any[]): ChatItem[] {
  const rebuilt: ChatItem[] = [];
  for (const ev of evs) {
    if (ev.type === "plan_update" && Array.isArray(ev.steps)) {
      planSteps.value = ev.steps;
    } else if (ev.type === "user_message" && ev.message) {
      rebuilt.push({ kind: "user", text: ev.message });
    } else if (ev.type === "assistant_message" && ev.message) {
      rebuilt.push(buildAssistantItem(ev));
    } else if (ev.type === "tool_result") {
      const res = ev.result || {};
      rebuilt.push({
        kind: "tool",
        tool: ev.tool,
        ok: res.ok !== false,
        summary: res.ok === false ? `失败：${res.error || "未知错误"}` : "已完成",
        route: typeof res.route === "string" ? res.route : undefined,
        snapshotId: typeof res.snapshot_id === "string" ? res.snapshot_id : undefined,
        detail: res.diff ? `${res.diff}\n\n${JSON.stringify(res, null, 2)}` : JSON.stringify(res, null, 2),
        expanded: false,
      });
    } else if (ev.type === "cancelled") {
      rebuilt.push({ kind: "system", text: ev.message || "任务已中止" });
    }
  }
  return rebuilt;
}

async function loadMoreHistory() {
  const box = chatBoxRef.value;
  const prevHeight = box ? box.scrollHeight : 0;
  if (hiddenHistoryCount.value > 0) {
    visibleCount.value += 20;
    nextTick(() => {
      if (box) box.scrollTop = box.scrollHeight - prevHeight;
    });
    return;
  }
  if (!hasMoreOnServer.value || loadingMore.value) return;
  loadingMore.value = true;
  try {
    const resp = await fetch(
      `/api/aimaster/projects/${props.projectId}/history/?limit=50&before=${historyStartIndex.value}`,
      { headers: authHeaders() },
    );
    if (!resp.ok) return;
    const data = await resp.json();
    const older = eventsToChatItems(Array.isArray(data.events) ? data.events : []);
    for (const it of older) {
      if (it.kind === "assistant") it.submitted = true;
    }
    chatItems.value = [...older, ...chatItems.value];
    visibleCount.value += older.length;
    historyStartIndex.value = typeof data.start_index === "number" ? data.start_index : 0;
    hasMoreOnServer.value = Boolean(data.has_more);
    nextTick(() => {
      if (box) box.scrollTop = box.scrollHeight - prevHeight;
    });
  } finally {
    loadingMore.value = false;
  }
}

async function loadProjectHistory() {
  try {
    const resp = await fetch(`/api/aimaster/projects/${props.projectId}/history/?limit=50`, {
      headers: authHeaders(),
    });
    if (!resp.ok) return;
    const data = await resp.json();
    const evs: any[] = Array.isArray(data.events) ? data.events : [];
    planSteps.value = Array.isArray(data.latest_plan) ? data.latest_plan : [];
    const rebuilt = eventsToChatItems(evs);
    for (let i = 0; i < rebuilt.length - 1; i++) {
      if (rebuilt[i].kind === "assistant") rebuilt[i].submitted = true;
    }
    chatItems.value = rebuilt;
    visibleCount.value = 12;
    historyStartIndex.value = typeof data.start_index === "number" ? data.start_index : 0;
    hasMoreOnServer.value = Boolean(data.has_more);
    if (data.active && data.session_id) {
      sessionId.value = data.session_id;
      const params = new URLSearchParams();
      if (data.stream_ticket) params.set("ticket", data.stream_ticket);
      if (typeof data.event_offset === "number") params.set("since", String(data.event_offset));
      const qs = params.toString() ? `?${params.toString()}` : "";
      if (data.turn_running) {
        startTurnTimer("已重新连接运行中的 AI Master...");
      }
      connectStream(data.session_id, qs);
    } else {
      sessionId.value = "";
    }
    scrollToBottom();
  } catch {
    /* 忽略拉取历史失败 */
  }
}

watch(
  () => [visible.value, props.projectId],
  ([isOpen]) => {
    if (isOpen && !thinking.value) {
      loadProjectHistory();
    }
  },
  { immediate: true },
);

async function resetConversation() {
  stopTurnTimer();
  es?.close();
  es = null;
  sessionId.value = "";
  visibleCount.value = 12;
  planSteps.value = [];
  pendingAuth.value = null;
  chatItems.value = [];
  streamingThinking.value = "";
  streamingContent.value = "";
  inputText.value = "";
  try {
    await fetch(`/api/aimaster/projects/${props.projectId}/history/`, {
      method: "DELETE",
      headers: authHeaders(),
    });
  } catch {
    /* 忽略清空异常 */
  }
}

function handleSend() {
  const text = inputText.value.trim();
  if (!text || thinking.value) return;
  inputText.value = "";
  sendText(text);
}

async function sendText(text: string) {
  if (!text.trim() || thinking.value) return;
  chatItems.value.push({ kind: "user", text });
  pendingAuth.value = null;
  startTurnTimer("正在装配项目上下文并思考...");
  scrollToBottom();

  try {
    if (!sessionId.value) {
      const resp = await fetch("/api/aimaster/sessions/", {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({
          project_id: props.projectId,
          goal: text,
          chat_mode: true,
          current_route: route.fullPath,
        }),
      });
      if (!resp.ok) throw new Error(`创建会话失败 (${resp.status})`);
      const data = await resp.json();
      sessionId.value = data.session_id;
      const ticketQuery = data.stream_ticket ? `?ticket=${encodeURIComponent(data.stream_ticket)}` : "";
      connectStream(sessionId.value, ticketQuery);
    } else {
      const resp = await fetch(`/api/aimaster/sessions/${sessionId.value}/message/`, {
        method: "POST",
        headers: authHeaders(),
        body: JSON.stringify({ message: text, current_route: route.fullPath }),
      });
      if (!resp.ok) {
        sessionId.value = "";
        stopTurnTimer();
        await sendText(text);
      }
    }
  } catch (err: any) {
    stopTurnTimer();
    chatItems.value.push({ kind: "system", text: `请求异常：${err?.message || "请检查后端服务是否正常运行"}` });
    scrollToBottom();
  }
}

function connectStream(sid: string, ticketQuery: string) {
  es?.close();
  es = new EventSource(`/api/aimaster/sessions/${sid}/stream/${ticketQuery}`);

  es.addEventListener("user_message", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    const msg = payload.message || "";
    const last = chatItems.value[chatItems.value.length - 1];
    if (msg && !(last?.kind === "user" && last.text === msg)) {
      chatItems.value.push({ kind: "user", text: msg });
      if (!thinking.value) startTurnTimer("同步多端新消息，AI Master 思考中...");
      scrollToBottom();
    }
  });

  es.addEventListener("status", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    if (payload.message) liveStageText.value = payload.message;
  });

  es.addEventListener("plan_update", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    if (Array.isArray(payload.steps)) {
      planSteps.value = payload.steps;
    }
  });

  es.addEventListener("thinking_delta", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    liveStageText.value = "Thinking...";
    streamingThinking.value += payload.delta || "";
    scrollToBottom();
  });

  es.addEventListener("assistant_delta", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    liveStageText.value = "正在输出回复...";
    streamingContent.value += payload.delta || "";
    scrollToBottom();
  });

  es.addEventListener("assistant_message", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    const sec = (elapsedMs.value / 1000).toFixed(1);
    const mergedPayload = { ...payload, message: payload.message || streamingContent.value || "" };
    chatItems.value.push(
      buildAssistantItem(
        mergedPayload,
        streamingThinking.value || undefined,
        sec,
        planSteps.value,
        turnToolsUsed.value,
      ),
    );
    streamingThinking.value = "";
    streamingContent.value = "";
    scrollToBottom();
  });

  es.addEventListener("final_report", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    const sec = (elapsedMs.value / 1000).toFixed(1);
    chatItems.value.push(buildAssistantItem(payload, streamingThinking.value || undefined, sec, planSteps.value, turnToolsUsed.value));
    streamingThinking.value = "";
    streamingContent.value = "";
    scrollToBottom();
  });

  es.addEventListener("tool_call", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    if (payload.tool) turnToolsUsed.value.push(String(payload.tool));
    liveStageText.value = `正在调用工具 ${payload.tool}...`;
    chatItems.value.push({
      kind: "tool",
      tool: payload.tool,
      summary: "执行中...",
      detail: JSON.stringify(payload.args || {}, null, 2),
      expanded: false,
    });
    scrollToBottom();
  });

  es.addEventListener("tool_result", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    const res = payload.result || {};
    const existing = [...chatItems.value].reverse().find((it) => it.kind === "tool" && it.tool === payload.tool && it.ok === undefined);
    if (existing) {
      existing.ok = res.ok !== false;
      existing.summary = res.ok === false ? `失败：${res.error || "未知错误"}` : "已完成";
      existing.route = typeof res.route === "string" ? res.route : undefined;
      existing.snapshotId = typeof res.snapshot_id === "string" ? res.snapshot_id : undefined;
      existing.detail = res.diff ? `${res.diff}\n\n${JSON.stringify(res, null, 2)}` : JSON.stringify(res, null, 2);
    } else {
      chatItems.value.push({
        kind: "tool",
        tool: payload.tool,
        ok: res.ok !== false,
        summary: res.ok === false ? `失败：${res.error || "未知错误"}` : "已完成",
        route: typeof res.route === "string" ? res.route : undefined,
        snapshotId: typeof res.snapshot_id === "string" ? res.snapshot_id : undefined,
        detail: res.diff ? `${res.diff}\n\n${JSON.stringify(res, null, 2)}` : JSON.stringify(res, null, 2),
        expanded: false,
      });
    }
    scrollToBottom();
  });

  es.addEventListener("auth_request", (e: MessageEvent) => {
    liveStageText.value = "等待你的高危操作授权...";
    pendingAuth.value = JSON.parse(e.data);
    scrollToBottom();
  });

  es.addEventListener("ui_action", (e: MessageEvent) => {
    const act = JSON.parse(e.data);
    if (act.action === "navigate" && act.route) router.push(act.route);
  });

  es.addEventListener("cancelled", (e: MessageEvent) => {
    const payload = JSON.parse(e.data);
    chatItems.value.push({ kind: "system", text: payload.message || "任务已中止" });
    stopTurnTimer();
    pendingAuth.value = null;
    scrollToBottom();
  });

  es.addEventListener("turn_done", () => {
    stopTurnTimer();
    pendingAuth.value = null;
    scrollToBottom();
  });

  es.addEventListener("done", () => {
    stopTurnTimer();
    pendingAuth.value = null;
    sessionId.value = "";
    es?.close();
  });

  es.onerror = () => {
    if (thinking.value) {
      stopTurnTimer();
      chatItems.value.push({ kind: "system", text: "实时连接已断开，请点击「新建对话」重试。" });
      sessionId.value = "";
      es?.close();
      scrollToBottom();
    }
  };
}

function isOptionSelected(item: ChatItem, opt: string): boolean {
  return Boolean(item.selectedOptions?.includes(opt));
}

function toggleOption(item: ChatItem, opt: string) {
  if (!item.selectedOptions) item.selectedOptions = [];
  if (item.uiCard?.mode === "multi") {
    const idx = item.selectedOptions.indexOf(opt);
    if (idx >= 0) item.selectedOptions.splice(idx, 1);
    else item.selectedOptions.push(opt);
  } else {
    item.selectedOptions = [opt];
  }
}

function canSubmitCard(item: ChatItem): boolean {
  const card = item.uiCard;
  if (!card) return false;
  if (card.options?.length) {
    const sel = item.selectedOptions || [];
    if (sel.some((s) => s !== "__custom__" || Boolean(item.customText?.trim()))) return true;
  }
  if (card.fields?.length) {
    return Object.values(item.formValues || {}).some((v) => Boolean(v.trim()));
  }
  return false;
}

function submitUiCard(item: ChatItem) {
  if (!canSubmitCard(item) || item.submitted || !item.uiCard) return;
  const parts: string[] = [];
  const sel = (item.selectedOptions || [])
    .map((s) => (s === "__custom__" ? (item.customText || "").trim() : s))
    .filter(Boolean);
  if (sel.length) parts.push(sel.join("、"));
  if (item.uiCard.fields?.length) {
    for (const f of item.uiCard.fields) {
      const v = (item.formValues?.[f.label] || "").trim();
      if (v) parts.push(`${f.label}：${v}`);
    }
  }
  item.submitted = true;
  sendText(parts.join("\n"));
}

async function rollbackSnapshot(item: ChatItem) {
  if (!item.snapshotId || item.rolledBack) return;
  try {
    const resp = await fetch("/api/aimaster/rollback/", {
      method: "POST",
      headers: authHeaders(),
      body: JSON.stringify({ snapshot_id: item.snapshotId }),
    });
    const data = await resp.json();
    if (data.ok) {
      item.rolledBack = true;
      chatItems.value.push({ kind: "system", text: `已回滚文件修改：${data.path || item.snapshotId}` });
      scrollToBottom();
    }
  } catch {
    /* ignore */
  }
}

async function sendAuth(decision: "grant_all" | "approve_step" | "deny") {
  if (!sessionId.value) return;
  await fetch(`/api/aimaster/sessions/${sessionId.value}/authorize/`, {
    method: "POST",
    headers: authHeaders(),
    body: JSON.stringify({ decision }),
  });
  pendingAuth.value = null;
}

async function cancelCurrentSession() {
  if (!sessionId.value) return;
  await fetch(`/api/aimaster/sessions/${sessionId.value}/cancel/`, {
    method: "POST",
    headers: authHeaders(),
  });
  pendingAuth.value = null;
}
</script>

<style scoped>
.master-dock-pane {
  position: sticky; top: 0; height: var(--app-vh, 100vh); flex-shrink: 0; display: flex; flex-direction: column;
  background: var(--bg-glass); border-left: 1px solid var(--line);
  box-shadow: -18px 0 50px -30px rgba(0, 0, 0, .7); z-index: 30;
  backdrop-filter: blur(26px) saturate(180%); -webkit-backdrop-filter: blur(26px) saturate(180%);
  animation: drawerSlideIn .32s var(--ease-out) both;
}
@keyframes drawerSlideIn { from { opacity: .4; transform: translateX(24px); } to { opacity: 1; transform: none; } }
.dock-header { display: flex; align-items: center; justify-content: space-between; padding: 13px 16px; border-bottom: 1px solid var(--line-soft); flex-shrink: 0; }
.dock-title { display: flex; align-items: center; gap: 8px; font-size: 14px; font-weight: 680; color: var(--ink); letter-spacing: -.01em; }
.dock-title::before { content: ''; width: 7px; height: 7px; border-radius: 50%; background: var(--brand); box-shadow: 0 0 10px var(--brand); }
.dock-close { border: none; background: transparent; color: var(--ink-3); font-size: 15px; cursor: pointer; padding: 2px 7px; border-radius: 7px; transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease); display: inline-flex; align-items: center; justify-content: center; }
.dock-close .el-icon { font-size: 14px; }
.dock-close:hover { background: var(--fill); color: var(--ink); transform: rotate(90deg); }
.drawer-resize-handle { position: absolute; left: -3px; top: 0; bottom: 0; width: 6px; cursor: ew-resize; z-index: 40; transition: background .15s; }
.drawer-resize-handle:hover, .drawer-resize-handle.dragging { background: rgba(52, 211, 153, .5); }
.master-chat { display: flex; flex-direction: column; flex: 1; min-height: 0; padding: 12px 14px; }
.chat-toolbar { display: flex; align-items: center; justify-content: space-between; margin-bottom: 10px; gap: 8px; }
.chat-hint { font-size: 12px; color: var(--ink-3); }
.live-plan-bar { margin-bottom: 10px; padding: 9px 11px; background: var(--surface); border: 1px solid var(--line-soft); border-radius: 10px; }
.plan-header { display: flex; align-items: center; justify-content: space-between; font-size: 11.5px; font-weight: 650; color: var(--ink-2); cursor: pointer; user-select: none; }
.plan-list { display: flex; flex-direction: column; gap: 5px; margin-top: 7px; }
.plan-item { display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-2); }
.plan-item.done { color: var(--ok-ink); }
.plan-item.in_progress { color: var(--brand-ink); font-weight: 600; }
.plan-item.failed { color: var(--danger-ink); }
.plan-dot { width: 14px; text-align: center; font-size: 11px; }
.chat-messages { flex: 1; overflow-y: auto; padding: 14px; background: color-mix(in srgb, var(--fill-2) 70%, transparent); border: 1px solid var(--line-soft); border-radius: 12px; margin-bottom: 12px; }
.empty-welcome { padding: 32px 14px; text-align: center; color: var(--ink-2); }
.welcome-badge {
  display: inline-block; padding: 2px 10px; font-size: 11px; font-weight: 700; letter-spacing: .04em;
  color: var(--brand-ink); background: var(--brand-soft); border: 1px solid rgba(52, 211, 153, .2);
  border-radius: 999px; margin-bottom: 10px;
}
.welcome-title { font-size: 18px; font-weight: 720; color: var(--ink); margin-bottom: 6px; letter-spacing: -.02em; }
.welcome-desc { font-size: 13px; margin-bottom: 16px; line-height: 1.6; color: var(--ink-3); }

.load-more-bar { display: flex; justify-content: center; margin-bottom: 12px; }
.load-more-btn { padding: 4px 14px; font-size: 12px; color: var(--ink-2); background: var(--surface); border: 1px solid var(--line); border-radius: 999px; cursor: pointer; transition: all var(--dur-fast) var(--ease); }
.load-more-btn:hover { color: var(--brand-ink); border-color: rgba(52, 211, 153, .4); background: var(--brand-soft); }
.msg-row { display: flex; margin-bottom: 14px; }
.msg-user { justify-content: flex-end; }
.msg-ai { justify-content: flex-start; }
.user-pill {
  max-width: 82%; padding: 9px 14px; border-radius: 14px 14px 4px 14px;
  background: var(--brand-grad); color: #04140d; font-size: 13px; line-height: 1.55;
  white-space: pre-wrap; word-break: break-word; font-weight: 550;
  box-shadow: 0 6px 18px -10px rgba(52, 211, 153, .8), inset 0 1px 0 rgba(255, 255, 255, .35);
  animation: popIn .26s var(--ease-out) both;
}

.ai-block {
  width: 100%; padding: 12px 14px; background: var(--surface); border: 1px solid var(--line-soft);
  border-radius: 12px; color: var(--ink); font-size: 13.5px; line-height: 1.7;
  box-shadow: var(--shadow-xs); animation: fadeUp .3s var(--ease-out) both;
}
.ai-live { border-color: rgba(52, 211, 153, .35); background: color-mix(in srgb, var(--brand-soft) 45%, var(--surface)); }

/* 类 Antigravity Worked for X · N/N steps 折叠卡片 */
.work-summary-wrap { margin-bottom: 10px; }
.work-header { display: inline-flex; align-items: center; gap: 8px; font-size: 12.5px; color: var(--ink-2); font-weight: 500; cursor: pointer; user-select: none; padding: 2px 0; }
.work-header:hover { color: var(--ink); }
.work-time { font-variant-numeric: tabular-nums; }
.work-chev { display: inline-flex; align-items: center; font-size: 12px; color: var(--ink-3); transition: transform .28s var(--ease-spring), color .18s var(--ease); }
.work-chev .el-icon { font-size: 1em; }
.work-chev.open { transform: rotate(90deg); }
.work-header:hover .work-chev { color: var(--brand-ink); }
.work-ring { width: 11px; height: 11px; border-radius: 50%; border: 2px solid var(--ink-2); display: inline-block; }
.work-ring.running { border-color: var(--brand); border-top-color: transparent; animation: spin-ring 1s linear infinite; }
@keyframes spin-ring { to { transform: rotate(360deg); } }
.work-steps-count { font-size: 12.5px; font-weight: 600; color: var(--ink); }
.work-panel { margin-top: 8px; padding: 12px 14px; border-radius: 12px; border: 1px solid var(--line-soft); background: color-mix(in srgb, var(--fill-2) 80%, transparent); backdrop-filter: blur(12px); }
.work-plan-list { display: flex; flex-direction: column; gap: 8px; }
.work-plan-row { display: flex; align-items: center; gap: 10px; font-size: 13px; color: var(--ink-2); }
.work-plan-row.in_progress { color: var(--ink); font-weight: 600; }
.work-plan-row.done { color: var(--ink); }
.work-circle { width: 16px; height: 16px; border-radius: 50%; border: 1.5px solid var(--ink-4); display: inline-flex; align-items: center; justify-content: center; font-size: 10px; flex-shrink: 0; color: var(--ink-4); }
.work-circle .el-icon { font-size: 10px; }
.wc-dot { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.work-circle.done { border-color: var(--ok); color: var(--ok); }
.work-circle.in_progress { border-color: var(--brand); color: var(--brand); animation: pulseDot 2s ease infinite; }
.work-circle.failed { border-color: var(--danger); color: var(--danger); }
.work-detail-pill { margin-top: 10px; display: flex; align-items: center; justify-content: space-between; padding: 7px 12px; border-radius: 9px; border: 1px solid var(--line-soft); background: var(--surface); font-size: 12px; color: var(--ink-2); cursor: pointer; transition: border-color var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease); }
.work-detail-pill:hover { border-color: rgba(52, 211, 153, .4); color: var(--ink); }
.pill-arrow { display: inline-flex; align-items: center; font-size: 13px; color: var(--ink-3); transition: transform .28s var(--ease-spring), color .18s var(--ease); }
.pill-arrow .el-icon { font-size: 1em; }
.pill-arrow.open { transform: rotate(90deg); }
.work-detail-pill:hover .pill-arrow { color: var(--brand-ink); }
.live-thought-scroll { margin-top: 8px; max-height: 180px; overflow-y: auto; border-radius: 8px; }

/* 思考过程折叠区 */
.thought-accordion { margin-bottom: 10px; border: 1px solid var(--line-soft); border-radius: 9px; background: color-mix(in srgb, var(--fill-2) 80%, transparent); overflow: hidden; }
.live-thought { margin-top: 8px; margin-bottom: 6px; max-height: 180px; overflow-y: auto; }
.thought-toggle { display: flex; align-items: center; gap: 6px; padding: 6px 10px; font-size: 12px; font-weight: 550; color: var(--ink-2); cursor: pointer; user-select: none; }
.thought-toggle:hover { background: var(--fill-2); }
.thought-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ink-4); }
.thought-content { padding: 8px 10px; border-top: 1px solid var(--line-soft); font-size: 12px; color: var(--ink-3); white-space: pre-wrap; line-height: 1.55; }

/* 工具执行步骤卡 */
.tool-step-card { margin-bottom: 10px; border: 1px solid var(--line-soft); border-radius: 9px; background: var(--surface); overflow: hidden; transition: border-color var(--dur-fast) var(--ease); }
.tool-step-card:hover { border-color: var(--line); }
.tool-step-header { display: flex; align-items: center; gap: 8px; padding: 7px 10px; font-size: 12px; cursor: pointer; user-select: none; }
.tool-step-header:hover { background: var(--fill-2); }
.step-icon { width: 16px; height: 16px; border-radius: 50%; display: inline-flex; align-items: center; justify-content: center; font-size: 10px; font-weight: 700; flex-shrink: 0; }
.step-icon .el-icon { font-size: 10px; }
.run-dot { width: 5px; height: 5px; border-radius: 50%; background: currentColor; }
.step-icon.ok { background: var(--ok-soft); color: var(--ok-ink); }
.step-icon.fail { background: var(--danger-soft); color: var(--danger-ink); }
.step-icon.running { background: var(--brand-soft); color: var(--brand-ink); animation: pulse-anim 1.2s infinite; }
.step-tool-name { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-weight: 650; color: var(--ink); }
.step-summary { flex: 1; color: var(--ink-3); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.step-chevron { display: inline-flex; align-items: center; color: var(--ink-4); font-size: 12px; margin-left: auto; transition: transform .28s var(--ease-spring), color .18s var(--ease); }
.step-chevron .el-icon { font-size: 1em; }
.step-chevron.open { transform: rotate(90deg); }
.tool-step-header:hover .step-chevron { color: var(--brand-ink); }
.tool-step-detail { margin: 0; padding: 9px 11px; border-top: 1px solid var(--line-soft); background: #0a0f0c; color: #d6f5e5; font-size: 11px; max-height: 180px; overflow: auto; }

/* Markdown 富文本美化 */
.md-body :deep(.md-p) { margin: 0 0 8px; }
.md-body :deep(.md-p:last-child) { margin-bottom: 0; }
.md-body :deep(.md-h) { margin: 10px 0 6px; font-weight: 700; color: var(--ink); font-size: 14px; letter-spacing: -.01em; }
.md-body :deep(.md-list) { margin: 4px 0 8px; padding-left: 18px; }
.md-body :deep(.md-list li) { margin-bottom: 4px; }
.md-body :deep(.md-inline-code) { padding: 1px 5px; margin: 0 2px; border-radius: 5px; background: var(--brand-soft); color: var(--brand-ink); font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px; }
.md-body :deep(.md-code-block) { margin: 8px 0; padding: 10px 12px; border-radius: 9px; background: #0a0f0c; color: #d6f5e5; font-size: 12px; overflow-x: auto; border: 1px solid rgba(52, 211, 153, .14); }
.md-body :deep(.md-quote) { margin: 6px 0; padding: 4px 10px; border-left: 3px solid var(--brand); background: var(--fill-2); color: var(--ink-2); border-radius: 0 6px 6px 0; }
.md-body :deep(.md-hr) { border: none; border-top: 1px solid var(--line-soft); margin: 10px 0; }
.md-body :deep(.md-table-wrap) { margin: 8px 0; overflow-x: auto; border: 1px solid var(--line-soft); border-radius: 9px; }
.md-body :deep(.md-table) { width: 100%; border-collapse: collapse; font-size: 12.5px; }
.md-body :deep(.md-table th) { background: var(--fill-2); color: var(--ink-2); font-weight: 650; text-align: left; padding: 7px 10px; border-bottom: 1px solid var(--line-soft); }
.md-body :deep(.md-table td) { padding: 7px 10px; border-bottom: 1px solid var(--line-soft); color: var(--ink); vertical-align: top; }
.md-body :deep(.md-table tr:last-child td) { border-bottom: none; }
.live-md { margin-top: 8px; }

/* 运行中状态栏 */
.live-status { display: flex; align-items: center; gap: 8px; font-size: 12px; color: var(--brand-ink); font-weight: 600; }
.pulse-dot { width: 8px; height: 8px; border-radius: 50%; background: var(--brand); animation: pulse-anim 1.2s infinite ease-in-out; flex-shrink: 0; }
@keyframes pulse-anim {
  0%, 100% { transform: scale(0.85); opacity: 0.45; }
  50% { transform: scale(1.25); opacity: 1; }
}
.live-label { flex: 1; }
.live-timer { font-variant-numeric: tabular-nums; color: var(--brand-ink); font-weight: 700; }

/* 动态交互卡片 */
.quick-row { display: flex; flex-wrap: wrap; gap: 6px; justify-content: center; }
.interact-card { margin-top: 12px; padding: 12px; background: color-mix(in srgb, var(--fill-2) 80%, transparent); border: 1px solid var(--line-soft); border-radius: 10px; }
.card-title { display: flex; align-items: center; justify-content: space-between; font-size: 12.5px; font-weight: 650; color: var(--ink-2); margin-bottom: 8px; }
.card-badges { display: flex; gap: 6px; align-items: center; }
.option-list { display: flex; flex-direction: column; gap: 6px; }
.option-item { display: flex; align-items: center; gap: 8px; padding: 8px 10px; background: var(--surface); border: 1px solid var(--line); border-radius: 9px; font-size: 12.5px; color: var(--ink); cursor: pointer; transition: all var(--dur-fast) var(--ease); }
.option-item:hover:not(.disabled) { border-color: rgba(52, 211, 153, .45); background: var(--brand-soft); transform: translateX(2px); }
.option-item.active { border-color: var(--brand); background: var(--brand-soft); color: var(--brand-ink); font-weight: 600; }
.option-item.disabled { opacity: 0.65; cursor: not-allowed; }
.option-radio { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--ink-4); flex-shrink: 0; position: relative; }
.option-radio.checked { border-color: var(--brand); }
.option-radio.checked::after { content: ""; position: absolute; inset: 2px; border-radius: 50%; background: var(--brand); }
.option-checkbox { width: 14px; height: 14px; border-radius: 4px; border: 2px solid var(--ink-4); flex-shrink: 0; position: relative; }
.option-checkbox.checked { border-color: var(--brand); background: var(--brand); }
.option-checkbox.checked::after { content: ""; position: absolute; left: 3px; top: 0px; width: 4px; height: 8px; border: solid #04140d; border-width: 0 2px 2px 0; transform: rotate(45deg); }
.custom-input { margin-top: 8px; }
.form-fields { display: flex; flex-direction: column; gap: 8px; }
.mt-8 { margin-top: 8px; }
.form-field-row { display: flex; flex-direction: column; gap: 4px; }
.field-label { font-size: 12px; color: var(--ink-2); font-weight: 550; }
.card-footer { display: flex; justify-content: flex-end; margin-top: 10px; }

.sys-note { text-align: center; font-size: 12px; color: var(--ink-3); margin: 8px 0; }
.auth-card { margin-bottom: 10px; }
.diff-preview { margin: 8px 0; padding: 8px 10px; border-radius: 8px; background: #0a0f0c; color: #d6f5e5; font-size: 11px; max-height: 160px; overflow: auto; white-space: pre; border: 1px solid rgba(52, 211, 153, .14); }
.auth-actions { display: flex; gap: 8px; margin-top: 8px; }

/* 底部现代输入框 */
.composer-box {
  display: flex; flex-direction: column; gap: 8px; padding: 9px 11px; background: var(--field-bg);
  border: 1px solid var(--line); border-radius: 12px;
  box-shadow: inset 0 1px 0 var(--btn-highlight);
  transition: border-color var(--dur) var(--ease), box-shadow var(--dur) var(--ease), background var(--dur) var(--ease);
}
.composer-box:hover { background: var(--field-bg-hover); border-color: color-mix(in srgb, var(--brand) 26%, var(--line)); }
.composer-box:focus-within {
  background: var(--field-bg-focus); border-color: transparent;
  box-shadow: inset 0 0 0 1.5px var(--brand), 0 0 0 4px var(--brand-soft), 0 12px 28px -20px rgba(34, 211, 238, .45);
}
.composer-box :deep(.el-textarea__inner) {
  border: none !important; box-shadow: none !important; padding: 2px 0; resize: none;
  background: transparent !important; min-height: 46px;
}
.composer-actions { display: flex; justify-content: flex-end; gap: 8px; }
</style>
