<template>
  <el-card shadow="never" class="worker-monitor-card">
    <template #header>
      <div class="card-header">
        <span>执行机负载与实时日志流（SSE）</span>
        <el-tag :type="connected ? 'success' : 'info'" size="small">
          {{ connected ? "实时连接中" : "未连接" }}
        </el-tag>
      </div>
    </template>

    <el-row :gutter="12" v-if="metrics">
      <el-col :span="8">
        <el-statistic title="CPU 负载 (1m / 5m)" :value="`${metrics.cpu_load?.['1m'] ?? '-'} / ${metrics.cpu_load?.['5m'] ?? '-'}`" />
      </el-col>
      <el-col :span="8">
        <el-statistic title="可用内存 (MB)" :value="metrics.memory_mb?.available ?? '-'" />
      </el-col>
      <el-col :span="8">
        <el-statistic title="队列积压 (heavy / sec)" :value="`${metrics.queues?.heavy_cpu_mem ?? 0} / ${metrics.queues?.security ?? 0}`" />
      </el-col>
    </el-row>

    <div class="log-box" v-if="logs.length">
      <div v-for="(item, idx) in logs" :key="idx" class="log-line">
        <span class="ts">[{{ item.ts }}]</span>
        <span class="stage" v-if="item.stage">[{{ item.stage }}]</span>
        <span>{{ item.message }}</span>
      </div>
    </div>
  </el-card>
</template>

<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref, watch } from "vue";

const props = defineProps<{ taskId?: string }>();
const connected = ref(false);
const metrics = ref<any>(null);
const logs = ref<any[]>([]);

let metricsEs: EventSource | null = null;
let logsEs: EventSource | null = null;

function connectMetrics() {
  metricsEs?.close();
  metricsEs = new EventSource("/api/stream/workers/metrics/");
  metricsEs.addEventListener("metrics", (ev: MessageEvent) => {
    connected.value = true;
    try {
      metrics.value = JSON.parse(ev.data);
    } catch {}
  });
  metricsEs.onerror = () => {
    connected.value = false;
  };
}

function connectLogs(taskId?: string) {
  logsEs?.close();
  logs.value = [];
  if (!taskId) return;
  logsEs = new EventSource(`/api/stream/tasks/${encodeURIComponent(taskId)}/logs/`);
  logsEs.addEventListener("log", (ev: MessageEvent) => {
    try {
      logs.value.push(JSON.parse(ev.data));
    } catch {}
  });
}

onMounted(() => {
  connectMetrics();
  connectLogs(props.taskId);
});

watch(() => props.taskId, (val) => connectLogs(val));

onBeforeUnmount(() => {
  metricsEs?.close();
  logsEs?.close();
});
</script>

<style scoped>
.card-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
}
.log-box {
  margin-top: 12px;
  max-height: 220px;
  overflow-y: auto;
  background: #111827;
  color: #e5e7eb;
  padding: 10px;
  border-radius: 6px;
  font-family: monospace;
  font-size: 12px;
}
.log-line {
  line-height: 1.5;
}
.ts {
  color: #9ca3af;
  margin-right: 6px;
}
.stage {
  color: #60a5fa;
  margin-right: 6px;
}
</style>
