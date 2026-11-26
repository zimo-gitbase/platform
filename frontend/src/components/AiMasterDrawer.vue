<template>
  <el-drawer v-model="visible" title="AI Master · 全能测试指挥官" size="460px">
    <div class="master-body">
      <div class="controls">
        <el-input v-model="goal" placeholder="输入测试指令，例如：全面深度测试当前项目并输出报告" clearable />
        <el-button type="primary" :loading="running" @click="startSession">下达指令</el-button>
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
        <div class="auth-actions">
          <el-button size="small" type="danger" @click="sendAuth('grant_all')">本次任务全权授权</el-button>
          <el-button size="small" type="primary" @click="sendAuth('approve_step')">仅确认本步</el-button>
          <el-button size="small" @click="sendAuth('deny')">拒绝</el-button>
        </div>
      </el-alert>

      <div class="stream-box">
        <div v-for="(ev, i) in events" :key="i" class="stream-item">
          <el-tag size="small" class="tag">{{ ev.type }}</el-tag>
          <span class="msg">{{ ev.message || ev.tool || JSON.stringify(ev) }}</span>
        </div>
      </div>
    </div>
  </el-drawer>
</template>

<script setup lang="ts">
import { ref } from "vue";
import { useRouter } from "vue-router";

const props = defineProps<{ projectId: number }>();
const visible = defineModel<boolean>("visible", { default: false });
const router = useRouter();

const goal = ref("");
const running = ref(false);
const sessionId = ref("");
const events = ref<any[]>([]);
const pendingAuth = ref<any>(null);
let es: EventSource | null = null;

async function startSession() {
  if (!goal.value.trim()) return;
  running.value = true;
  events.value = [];
  pendingAuth.value = null;

  const resp = await fetch("/api/aimaster/sessions/", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ project_id: props.projectId, goal: goal.value }),
  });
  const data = await resp.json();
  sessionId.value = data.session_id;

  es?.close();
  es = new EventSource(`/api/aimaster/sessions/${sessionId.value}/stream/`);
  for (const type of ["thought", "tool_call", "tool_result", "final_report"]) {
    es.addEventListener(type, (e: MessageEvent) => {
      events.value.push(JSON.parse(e.data));
    });
  }
  es.addEventListener("auth_request", (e: MessageEvent) => {
    pendingAuth.value = JSON.parse(e.data);
  });
  es.addEventListener("ui_action", (e: MessageEvent) => {
    const act = JSON.parse(e.data);
    if (act.action === "navigate" && act.route) router.push(act.route);
  });
  es.addEventListener("done", () => {
    running.value = false;
    es?.close();
  });
}

async function sendAuth(decision: "grant_all" | "approve_step" | "deny") {
  if (!sessionId.value) return;
  await fetch(`/api/aimaster/sessions/${sessionId.value}/authorize/`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ decision }),
  });
  pendingAuth.value = null;
}
</script>

<style scoped>
.controls { display: flex; gap: 8px; margin-bottom: 12px; }
.auth-card { margin-bottom: 12px; }
.auth-actions { display: flex; gap: 8px; margin-top: 8px; }
.stream-box { background: #0f172a; color: #e2e8f0; padding: 12px; border-radius: 6px; max-height: 460px; overflow-y: auto; font-size: 12px; }
.stream-item { margin-bottom: 6px; line-height: 1.5; }
.tag { margin-right: 6px; }
</style>
