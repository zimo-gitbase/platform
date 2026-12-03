<template>
  <!-- ================= 1. 关联内容速览抽屉栈 (最多 2 层叠加) ================= -->
  <el-drawer
    v-model="drawerState.open"
    direction="rtl"
    size="640px"
    :with-header="false"
    class="entity-drawer"
    @closed="onDrawerClosed"
  >
    <div v-if="currentEntity" class="ed-wrap">
      <!-- 抽屉顶栏：支持抽屉栈内有序回退 + 一键全屏跳转 -->
      <div class="ed-header">
        <div class="ed-left">
          <button
            v-if="drawerState.stack.length > 1"
            class="ed-back"
            title="退回上一层抽屉"
            @click="popEntityDrawer"
          >
            <el-icon><ArrowLeft /></el-icon>
            <span>返回 {{ prevEntityLabel }}</span>
          </button>
          <span class="ed-badge" :class="'b-' + currentEntity.type">{{ typeBadge }}</span>
          <span class="ed-code mono">{{ detail?.code || currentEntity.code || ('#' + currentEntity.id) }}</span>
          <span class="ed-layer" v-if="drawerState.stack.length > 1">
            层 {{ drawerState.stack.length }}/2
          </span>
        </div>
        <div class="ed-actions">
          <el-button v-if="resolvedId" size="small" type="primary" plain @click="goFullPage">
            打开完整详情页 ↗
          </el-button>
          <button class="ed-close" title="关闭 (Esc)" @click="closeEntityDrawer"><el-icon><Close /></el-icon></button>
        </div>
      </div>

      <!-- 抽屉内容区 -->
      <div v-if="loading" class="ed-loading">
        <el-skeleton :rows="6" animated />
      </div>
      <div v-else-if="errMsg" class="ed-error">
        <div class="callout warn">{{ errMsg }}</div>
      </div>
      <div v-else-if="detail" class="ed-body">
        <h2 class="ed-title">{{ detail.title || currentEntity.title || detail.file_path }}</h2>
        <div class="ed-meta">
          <el-tag v-if="detail.status" size="small" :type="statusType(detail.status)">
            {{ statusLabel(detail.status) }}
          </el-tag>
          <el-tag v-if="detail.severity" size="small" type="danger">{{ detail.severity }}</el-tag>
          <span v-if="detail.kind" class="chip">{{ detail.kind }}</span>
          <span v-if="detail.priority" class="chip">{{ detail.priority }}</span>
          <span v-if="detail.current_version" class="chip">v{{ detail.current_version }}</span>
        </div>

        <!-- A. 需求速览 -->
        <template v-if="currentEntity.type === 'requirement'">
          <div class="ed-sec" v-if="detail.versions?.length">
            <div class="ed-sec-h">最新需求正文 (v{{ detail.versions[0].version_no }})</div>
            <pre class="ed-pre">{{ detail.versions[0].content }}</pre>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">关联测试用例 ({{ detail.testcases?.length || 0 }}) · 点击直接在抽屉叠加预览</div>
            <div v-if="detail.testcases?.length" class="ed-refs">
              <EntityRef
                v-for="c in detail.testcases"
                :key="c.id"
                type="testcase"
                :id="c.id"
                :code="c.code"
                :title="c.title"
              />
            </div>
            <div v-else class="dim">暂无关联用例</div>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">关联缺陷 ({{ detail.defects?.length || 0 }})</div>
            <div v-if="detail.defects?.length" class="ed-refs">
              <EntityRef
                v-for="d in detail.defects"
                :key="d.id"
                type="defect"
                :id="d.id"
                :code="d.code"
                :title="d.title"
              />
            </div>
            <div v-else class="dim">暂无关联缺陷</div>
          </div>
        </template>

        <!-- B. 用例速览 -->
        <template v-else-if="currentEntity.type === 'testcase'">
          <div class="ed-sec" v-if="detail.preconditions">
            <div class="ed-sec-h">前置条件</div>
            <p class="ed-p">{{ detail.preconditions }}</p>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">测试步骤 ({{ detail.steps?.length || 0 }})</div>
            <ol v-if="detail.steps?.length" class="ed-steps">
              <li v-for="(s, idx) in detail.steps" :key="idx">
                <b>{{ s.action || s.step || '—' }}</b>
                <div class="dim">预期：{{ s.expected || s.expect || '—' }}</div>
              </li>
            </ol>
            <div v-else class="dim">暂无步骤</div>
          </div>
          <div class="ed-sec" v-if="detail.test_data?.data_checks?.length">
            <div class="ed-sec-h">数据层断言 ({{ detail.test_data.data_checks.length }})</div>
            <div v-for="(chk, i) in detail.test_data.data_checks" :key="i" class="ed-check">
              <span class="mono">{{ chk.table }}</span> · {{ chk.assert }}
            </div>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">关联需求 ({{ detail.requirements?.length || 0 }})</div>
            <div v-if="detail.requirements?.length" class="ed-refs">
              <EntityRef
                v-for="r in detail.requirements"
                :key="r.id"
                type="requirement"
                :id="r.id"
                :code="r.code"
                :title="r.title"
                :version="r.requirement_version"
              />
            </div>
            <div v-else class="dim">未关联需求</div>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">关联缺陷 ({{ detail.defects?.length || 0 }})</div>
            <div v-if="detail.defects?.length" class="ed-refs">
              <EntityRef
                v-for="d in detail.defects"
                :key="d.id"
                type="defect"
                :id="d.id"
                :code="d.code"
                :title="d.title"
              />
            </div>
            <div v-else class="dim">暂无关联缺陷</div>
          </div>
        </template>

        <!-- C. 缺陷速览 -->
        <template v-else-if="currentEntity.type === 'defect'">
          <div class="ed-sec" v-if="detail.description || detail.versions?.length">
            <div class="ed-sec-h">缺陷现象与证据</div>
            <pre class="ed-pre">{{ detail.description || detail.versions?.[0]?.description || '—' }}</pre>
          </div>
          <div class="ed-sec" v-if="detail.fix_suggestion">
            <div class="ed-sec-h">修复建议摘要</div>
            <p class="ed-p">{{ detail.fix_suggestion.summary }}</p>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">触发该缺陷的用例 ({{ detail.testcases?.length || 0 }})</div>
            <div v-if="detail.testcases?.length" class="ed-refs">
              <EntityRef
                v-for="c in detail.testcases"
                :key="c.id"
                type="testcase"
                :id="c.id"
                :code="c.code"
                :title="c.title"
              />
            </div>
            <div v-else class="dim">未关联触发用例</div>
          </div>
          <div class="ed-sec">
            <div class="ed-sec-h">来源需求 ({{ detail.requirements?.length || 0 }})</div>
            <div v-if="detail.requirements?.length" class="ed-refs">
              <EntityRef
                v-for="r in detail.requirements"
                :key="r.id"
                type="requirement"
                :id="r.id"
                :code="r.code"
                :title="r.title"
              />
            </div>
            <div v-else class="dim">孤儿缺陷（未关联需求）</div>
          </div>
        </template>
      </div>
    </div>
  </el-drawer>

  <!-- ================= 2. 全局命令与功能入口快速检索面板 (Cmd/Ctrl + K) ================= -->
  <el-dialog
    v-model="commandPaletteOpen"
    width="580px"
    :show-close="false"
    class="cmd-dialog"
    @opened="focusCmdInput"
  >
    <div class="cmd-box">
      <div class="cmd-input-row">
        <el-icon class="cmd-ico"><Search /></el-icon>
        <input
          ref="cmdInputRef"
          v-model="cmdQuery"
          class="cmd-input"
          placeholder="搜索全部功能入口、用例 (TC-*)、需求 (REQ-*)、缺陷 (BUG-*)…"
          @keydown.down.prevent="moveSelection(1)"
          @keydown.up.prevent="moveSelection(-1)"
          @keydown.enter.prevent="executeSelected"
        />
        <span class="cmd-esc" @click="commandPaletteOpen = false">ESC</span>
      </div>
      <div class="cmd-list">
        <div
          v-for="(item, idx) in filteredCommands"
          :key="item.key"
          class="cmd-item"
          :class="{ active: idx === selectedIdx }"
          @mouseenter="selectedIdx = idx"
          @click="runCommandItem(item)"
        >
          <span class="cmd-tag" :class="'ct-' + item.kind">{{ item.kindLabel }}</span>
          <span class="cmd-title">{{ item.title }}</span>
          <span class="cmd-sub">{{ item.sub }}</span>
        </div>
        <div v-if="!filteredCommands.length" class="cmd-empty">
          未找到匹配的功能入口或项目资产
        </div>
      </div>
    </div>
  </el-dialog>
</template>

<script setup lang="ts">
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { ArrowLeft, Search } from '@element-plus/icons-vue'
import { api } from '../api'
import { usePlatformStore } from '../store'
import { statusLabel, statusType } from '../status'
import {
  drawerState,
  popEntityDrawer,
  closeEntityDrawer,
  entityRouteUrl,
  commandPaletteOpen,
  openEntityDrawer,
} from '../navigation'
import EntityRef from './EntityRef.vue'

const router = useRouter()
const store = usePlatformStore()

const loading = ref(false)
const errMsg = ref('')
const detail = ref<any>(null)
const resolvedId = ref<number | undefined>(undefined)

// 缓存项目资产索引，用于只传了 code (如 'TC-001') 时自动反查 ID
const overviewCache = ref<{ projectId: number; data: any } | null>(null)

const currentEntity = computed(() =>
  drawerState.stack.length ? drawerState.stack[drawerState.stack.length - 1] : null
)

const prevEntityLabel = computed(() => {
  if (drawerState.stack.length < 2) return ''
  const prev = drawerState.stack[drawerState.stack.length - 2]
  return prev.code || `#${prev.id}`
})

const typeBadge = computed(() => {
  switch (currentEntity.value?.type) {
    case 'requirement':
      return '需求详情速览'
    case 'testcase':
      return '用例详情速览'
    case 'defect':
      return '缺陷详情速览'
    case 'code':
      return '代码产物速览'
    default:
      return '关联详情'
  }
})

async function ensureOverview(pid: number) {
  if (overviewCache.value && overviewCache.value.projectId === pid) {
    return overviewCache.value.data
  }
  const data = await api.projectOverview(pid)
  overviewCache.value = { projectId: pid, data }
  return data
}

async function loadEntityDetail() {
  const ent = currentEntity.value
  if (!ent) return
  loading.value = true
  errMsg.value = ''
  detail.value = null
  resolvedId.value = ent.id

  try {
    let targetId = ent.id
    const pid = ent.projectId || store.currentId
    if (!targetId && ent.code && pid) {
      const ov = await ensureOverview(pid)
      const cleanCode = ent.code.split(' ')[0].trim()
      if (ent.type === 'requirement') {
        targetId = ov.requirements?.find((x: any) => x.code === cleanCode)?.id
      } else if (ent.type === 'testcase') {
        targetId = ov.testcases?.find((x: any) => x.code === cleanCode)?.id
      } else if (ent.type === 'defect') {
        targetId = ov.defects?.find((x: any) => x.code === cleanCode)?.id
      }
      resolvedId.value = targetId
    }

    if (!targetId) {
      errMsg.value = `未找到编号 ${ent.code || ''} 的详细记录`
      return
    }

    if (ent.type === 'requirement') {
      detail.value = await api.requirement(targetId)
    } else if (ent.type === 'testcase') {
      detail.value = await api.testcase(targetId)
    } else if (ent.type === 'defect') {
      detail.value = await api.defect(targetId)
    } else if (ent.type === 'code') {
      detail.value = await api.artifact(targetId)
    }
  } catch (e: any) {
    errMsg.value = e?.message || '加载关联详情失败'
  } finally {
    loading.value = false
  }
}

watch(
  () => [drawerState.open, drawerState.stack.length, currentEntity.value?.id, currentEntity.value?.code],
  () => {
    if (drawerState.open && currentEntity.value) {
      loadEntityDetail()
    }
  }
)

function goFullPage() {
  if (!currentEntity.value || !resolvedId.value) return
  const url = entityRouteUrl({ ...currentEntity.value, id: resolvedId.value })
  if (url) {
    closeEntityDrawer()
    router.push(url)
  }
}

function onDrawerClosed() {
  drawerState.stack = []
}

// ================= Cmd/Ctrl + K 命令搜索实现 =================
const cmdQuery = ref('')
const selectedIdx = ref(0)
const cmdInputRef = ref<HTMLInputElement | null>(null)

function focusCmdInput() {
  cmdQuery.value = ''
  selectedIdx.value = 0
  if (store.currentId) {
    ensureOverview(store.currentId).catch(() => {})
  }
  setTimeout(() => cmdInputRef.value?.focus(), 50)
}

const navCommands = computed(() => {
  const pid = store.currentId || 0
  return [
    { key: 'nav-wb', kind: 'nav', kindLabel: '工作台', title: '项目质量工作台 (Overview)', sub: '1. 总览与自主引擎', path: '/' },
    { key: 'nav-pipe', kind: 'nav', kindLabel: '自主执行', title: '一键流水线与自主测试中心 (Pipeline)', sub: '1. 总览与自主引擎', path: `/pipeline/${pid}` },
    { key: 'nav-disc', kind: 'nav', kindLabel: '测试设计', title: '接口发现与高阶场景生成 (Discovery)', sub: '2. 测试资产与设计', path: `/discovery/${pid}` },
    { key: 'nav-matrix', kind: 'nav', kindLabel: '溯源矩阵', title: '需求↔用例↔缺陷 双向追溯矩阵 (Matrix)', sub: '2. 测试资产与设计', path: `/matrix/${pid}` },
    { key: 'nav-el', kind: 'nav', kindLabel: '元素库', title: 'Web / 移动 / 桌面元素与 Page Object 库', sub: '2. 测试资产与设计', path: `/elements/${pid}` },
    { key: 'nav-td', kind: 'nav', kindLabel: '测试数据', title: '参数化数据集与组合测试矩阵', sub: '2. 测试资产与设计', path: `/testdata/${pid}` },
    { key: 'nav-plans', kind: 'nav', kindLabel: '执行编排', title: '测试计划与定时回归调度 (Plans)', sub: '3. 执行编排与专项', path: `/plans/${pid}` },
    { key: 'nav-sec', kind: 'nav', kindLabel: '安全扫描', title: '五引擎安全基线扫描 (Security)', sub: '3. 执行编排与专项', path: `/security/${pid}` },
    { key: 'nav-perf', kind: 'nav', kindLabel: '性能压测', title: '并发性能与 SLA 检查 (Perf)', sub: '3. 执行编排与专项', path: `/perf/${pid}` },
    { key: 'nav-chaos', kind: 'nav', kindLabel: '混沌工程', title: '故障注入与韧性验证 (Chaos)', sub: '3. 执行编排与专项', path: `/chaos/${pid}` },
    { key: 'nav-rep', kind: 'nav', kindLabel: '质量报告', title: '质量报告、发布判断与定时门禁 (Report)', sub: '4. 缺陷协同与度量', path: `/report/${pid}` },
    { key: 'nav-eff', kind: 'nav', kindLabel: '效果基准', title: '历史缺陷可检测性与真实召回率 (Effectiveness)', sub: '4. 缺陷协同与度量', path: `/effectiveness/${pid}` },
    { key: 'nav-bm', kind: 'nav', kindLabel: '度量基准', title: 'L2 失败归因准确率与历史 BUG 复现 (Benchmark)', sub: '4. 缺陷协同与度量', path: `/benchmark/${pid}` },
    { key: 'nav-iso', kind: 'nav', kindLabel: 'ISO 标准', title: 'ISO 29119 测试计划、过程审计与覆盖率汇总', sub: '4. 缺陷协同与度量', path: `/iso/${pid}` },
    { key: 'nav-kb', kind: 'nav', kindLabel: '知识库', title: '项目知识库与架构内省快照 (Knowledge)', sub: '5. 环境与系统治理', path: `/knowledge/${pid}` },
    { key: 'nav-cap', kind: 'nav', kindLabel: '能力自评', title: '平台能力自评与适配矩阵 (Capability Audit)', sub: '5. 环境与系统治理', path: `/capability/${pid}` },
    { key: 'nav-env', kind: 'nav', kindLabel: '执行环境', title: '多端执行环境探针与 Appium 设备池', sub: '5. 环境与系统治理', path: `/environment/${pid}` },
    { key: 'nav-mem', kind: 'nav', kindLabel: '成员权限', title: '项目成员管理与变更审计日志 (Members)', sub: '5. 环境与系统治理', path: `/members/${pid}` },
    { key: 'nav-maint', kind: 'nav', kindLabel: '系统运维', title: '数据库/媒体证据备份与历史清理 (Maintenance)', sub: '5. 环境与系统治理', path: `/maintenance/${pid}` },
  ]
})

const filteredCommands = computed(() => {
  const q = cmdQuery.value.trim().toLowerCase()
  const items: any[] = [...navCommands.value]
  const ov = overviewCache.value?.data
  if (ov) {
    for (const r of (ov.requirements || []).slice(0, 40)) {
      items.push({
        key: `req-${r.id}`,
        kind: 'requirement',
        kindLabel: '需求',
        title: `${r.code} · ${r.title}`,
        sub: `v${r.current_version} · 点击速览或跳转`,
        entity: { type: 'requirement', id: r.id, code: r.code, title: r.title },
      })
    }
    for (const c of (ov.testcases || []).slice(0, 60)) {
      items.push({
        key: `tc-${c.id}`,
        kind: 'testcase',
        kindLabel: '用例',
        title: `${c.code} · ${c.title}`,
        sub: `${c.kind} · v${c.current_version}`,
        entity: { type: 'testcase', id: c.id, code: c.code, title: c.title },
      })
    }
    for (const d of (ov.defects || []).slice(0, 40)) {
      items.push({
        key: `bug-${d.id}`,
        kind: 'defect',
        kindLabel: '缺陷',
        title: `${d.code} · ${d.title}`,
        sub: d.status,
        entity: { type: 'defect', id: d.id, code: d.code, title: d.title },
      })
    }
  }
  if (!q) return items.slice(0, 14)
  return items
    .filter((it) => (it.title + ' ' + it.sub + ' ' + it.kindLabel).toLowerCase().includes(q))
    .slice(0, 18)
})

watch(cmdQuery, () => {
  selectedIdx.value = 0
})

function moveSelection(delta: number) {
  const len = filteredCommands.value.length
  if (!len) return
  selectedIdx.value = (selectedIdx.value + delta + len) % len
}

function executeSelected() {
  const item = filteredCommands.value[selectedIdx.value]
  if (item) runCommandItem(item)
}

function runCommandItem(item: any) {
  commandPaletteOpen.value = false
  if (item.path) {
    router.push(item.path)
  } else if (item.entity) {
    openEntityDrawer(item.entity, router)
  }
}

function onGlobalKeydown(e: KeyboardEvent) {
  if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    commandPaletteOpen.value = !commandPaletteOpen.value
  }
}

onMounted(() => window.addEventListener('keydown', onGlobalKeydown))
onUnmounted(() => window.removeEventListener('keydown', onGlobalKeydown))
</script>

<style scoped>
.ed-wrap {
  display: flex;
  flex-direction: column;
  height: 100%;
  color: var(--ink);
}
.ed-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 14px 18px;
  border-bottom: 1px solid var(--line);
  background: var(--surface-2);
}
.ed-left {
  display: flex;
  align-items: center;
  gap: 8px;
  min-width: 0;
  flex-wrap: wrap;
}
.ed-back {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 4px 9px;
  border-radius: 6px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
}
.ed-back:hover {
  border-color: var(--brand);
  color: var(--brand);
}
.ed-badge {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--brand-soft);
  color: var(--brand);
}
.ed-badge.b-defect {
  background: var(--danger-soft);
  color: var(--danger);
}
.ed-badge.b-testcase {
  background: var(--ok-soft);
  color: var(--ok);
}
.ed-code {
  font-weight: 700;
  font-size: 13.5px;
}
.ed-layer {
  font-size: 11px;
  color: var(--ink-3);
  background: var(--fill);
  padding: 1px 6px;
  border-radius: 4px;
}
.ed-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.ed-close {
  width: 28px;
  height: 28px;
  border-radius: 6px;
  border: none;
  background: transparent;
  color: var(--ink-3);
  cursor: pointer;
  font-size: 14px;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease), transform var(--dur) var(--ease-spring);
}
.ed-close .el-icon { font-size: 14px; }
.ed-close:hover {
  background: var(--fill);
  color: var(--ink);
  transform: rotate(90deg);
}
.ed-loading,
.ed-error,
.ed-body {
  padding: 18px 20px;
  overflow-y: auto;
  flex: 1;
}
.ed-title {
  font-size: 19px;
  font-weight: 700;
  margin: 0 0 10px;
  line-height: 1.35;
}
.ed-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
.ed-sec {
  margin-top: 18px;
  padding-top: 14px;
  border-top: 1px solid var(--line-soft);
}
.ed-sec-h {
  font-size: 12px;
  font-weight: 600;
  color: var(--ink-3);
  margin-bottom: 8px;
  text-transform: uppercase;
  letter-spacing: 0.02em;
}
.ed-pre {
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 8px;
  padding: 12px;
  font-size: 12.5px;
  line-height: 1.55;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 240px;
  overflow-y: auto;
  margin: 0;
}
.ed-p {
  font-size: 13.5px;
  line-height: 1.6;
  color: var(--ink-2);
  margin: 0;
}
.ed-steps {
  margin: 0;
  padding-left: 20px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
}
.ed-check {
  padding: 6px 10px;
  border-radius: 6px;
  background: var(--surface-2);
  font-size: 12.5px;
  margin-bottom: 6px;
}
.ed-refs {
  display: flex;
  flex-wrap: wrap;
  gap: 4px;
}

/* 命令搜索面板 */
.cmd-box {
  display: flex;
  flex-direction: column;
}
.cmd-input-row {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 13px;
  margin-bottom: 8px;
  background: var(--field-bg);
  border: 1px solid var(--line);
  border-radius: 12px;
  box-shadow: inset 0 1px 0 var(--btn-highlight);
  transition: background .24s var(--ease), border-color .24s var(--ease), box-shadow .24s var(--ease);
}
.cmd-input-row:hover { background: var(--field-bg-hover); border-color: color-mix(in srgb, var(--brand) 26%, var(--line)); }
.cmd-input-row:focus-within {
  background: var(--field-bg-focus);
  border-color: transparent;
  box-shadow: inset 0 0 0 1.5px var(--brand), 0 0 0 4px var(--brand-soft);
}
.cmd-ico {
  font-size: 17px;
  color: var(--brand);
  transition: transform .3s var(--ease-spring);
}
.cmd-input-row:focus-within .cmd-ico { transform: scale(1.12); }
.cmd-input {
  flex: 1;
  border: none;
  outline: none;
  background: transparent;
  color: var(--ink);
  font-size: 15px;
  font-family: inherit;
  caret-color: var(--brand);
}
.cmd-input::placeholder { color: var(--ink-ph); }
.cmd-esc {
  font-size: 11px;
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--fill);
  color: var(--ink-3);
  cursor: pointer;
}
.cmd-list {
  max-height: 360px;
  overflow-y: auto;
  margin-top: 8px;
  display: flex;
  flex-direction: column;
  gap: 2px;
}
.cmd-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 9px 10px;
  border-radius: 8px;
  cursor: pointer;
  transition: background 0.12s;
}
.cmd-item.active {
  background: var(--brand-soft);
}
.cmd-tag {
  font-size: 11px;
  font-weight: 600;
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--fill);
  color: var(--ink-2);
  flex-shrink: 0;
}
.cmd-tag.ct-nav {
  background: var(--brand-soft);
  color: var(--brand);
}
.cmd-tag.ct-defect {
  background: var(--danger-soft);
  color: var(--danger);
}
.cmd-tag.ct-testcase {
  background: var(--ok-soft);
  color: var(--ok);
}
.cmd-title {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--ink);
  flex: 1;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.cmd-sub {
  font-size: 11.5px;
  color: var(--ink-3);
  flex-shrink: 0;
}
.cmd-empty {
  padding: 28px;
  text-align: center;
  color: var(--ink-3);
  font-size: 13px;
}
</style>
