<template>
  <el-config-provider :locale="elLocale">
  <router-view v-if="route.path === '/login' || route.path === '/onboarding'" />
  <div class="shell" v-else>
    <!-- 极光环境层：低饱和信号色缓慢漂移，给玻璃材质提供折射来源 -->
    <div class="app-ambient" aria-hidden="true">
      <i class="amb amb-a"></i>
      <i class="amb amb-b"></i>
      <i class="amb amb-c"></i>
    </div>
    <!-- ================= 侧边栏 ================= -->
    <aside
      class="side"
      :class="{ rail: collapsed }"
      @mouseenter="onSideEnter"
      @mouseleave="onSideLeave"
    >
      <div class="brandrow">
        <div class="logo"><el-icon :size="19"><CircleCheckFilled /></el-icon></div>
        <div class="brandtext side-fade">
          <div class="brand">{{ t('app.brand') }}</div>
          <div class="brandsub"><span class="brand-live"></span>{{ t('app.brandsub') }}</div>
        </div>
      </div>

      <!-- 项目切换：这是全局作用域，收拢态平滑切换为圆点徽章 -->
      <div class="project-slot">
        <div class="projectbox side-collapse-y">
          <div class="plabel">{{ t('app.currentProject') }}</div>
          <el-select
            v-model="currentIdModel"
            :placeholder="store.projectsLoading ? '正在加载项目…' : store.projectsError ? '项目列表加载失败' : t('app.selectProject')"
            class="pswitch"
            data-testid="project-switcher"
            :loading="store.projectsLoading"
            @change="onSwitch"
            @visible-change="onProjectSelectVisibleChange"
            :disabled="store.projectsLoading || !store.projects.length"
          >
            <el-option v-for="p in store.projects" :key="p.id" :label="p.key + ' · ' + p.name" :value="p.id">
              <div class="optrow"><span class="optkey">{{ p.key }}</span><span>{{ p.name }}</span></div>
            </el-option>
          </el-select>
          <button class="quick-find-btn" @click="commandPaletteOpen = true">
            <el-icon><Search /></el-icon>
            <span>查找功能 / 编号…</span>
            <kbd>⌘K</kbd>
          </button>
          <button class="quick-find-btn" @click="aiMasterOpen = true" style="margin-top: 6px;">
            <el-icon><Promotion /></el-icon>
            <span>AI Master 指挥官</span>
          </button>
          <div v-if="store.projectsError" class="project-error" data-testid="project-load-error" role="alert">
            <span>项目加载失败：{{ store.projectsError }}</span>
            <button type="button" class="newproj" data-testid="project-retry" :disabled="store.projectsLoading" @click="retryProjects">重试加载项目</button>
          </div>
          <div v-else-if="store.projectsLoaded && !store.projects.length" class="newproj hint">{{ t('app.noProjects') }}</div>
        </div>
        <el-tooltip :content="projectLabel || t('app.noProject')" placement="right" :disabled="!collapsed">
          <div class="raildot" :class="{ on: !!store.currentId }">{{ (store.currentProject?.key || '·').slice(0, 1) }}</div>
        </el-tooltip>
      </div>

      <!-- 导航：按「你在流程的哪一步」分组 -->
      <div class="nav-head-bar side-collapse-y">
        <span class="nav-head-label">导航菜单</span>
        <button class="nav-toggle-all-btn" @click="toggleAllNavGroups">
          <el-icon><Expand v-if="allGroupsCollapsed" /><Fold v-else /></el-icon>
          <span>{{ allGroupsCollapsed ? '全部展开' : '全部收拢' }}</span>
        </button>
      </div>
      <nav class="nav">
        <el-tooltip :content="t('page.workbench')" placement="right" :disabled="!collapsed">
          <router-link to="/" class="navitem nav-home" :class="{ active: route.path === '/' }">
            <span class="tile"><el-icon class="ni"><Monitor /></el-icon></span>
            <span class="nl side-fade">{{ t('page.workbench') }}</span>
          </router-link>
        </el-tooltip>
        <div class="nav-divider"></div>
        <template v-for="g in navGroups" :key="g.step">
          <div
            class="navgroup navgroup-toggle side-collapse-y"
            :class="['ng-c-' + g.step, { 'is-open': !isGroupCollapsed(g.step) }]"
            @click="toggleNavGroup(g.step)"
          >
            <span class="gstep">{{ g.step }}</span>
            <span class="gtitle side-fade">{{ g.title }}</span>
            <el-icon class="gchev side-fade" :class="{ 'is-open': !isGroupCollapsed(g.step) }"><ArrowRight /></el-icon>
          </div>
          <div class="navgroup-rail"></div>
          <template v-if="collapsed || !isGroupCollapsed(g.step)">
            <el-tooltip v-for="it in g.items" :key="it.path" :content="it.label" placement="right" :disabled="!collapsed">
              <router-link :to="it.path" class="navitem" :class="{ active: isActive(it.path) }">
                <span class="tile" :class="'t-' + it.tint"><el-icon class="ni"><component :is="it.icon" /></el-icon></span>
                <span class="nl side-fade">{{ it.label }}</span>
                <span v-if="it.badge" class="nbadge side-fade">{{ it.badge }}</span>
              </router-link>
            </el-tooltip>
          </template>
        </template>
        <p v-if="!cid" class="navhint side-collapse-y">{{ t('app.navHint') }}</p>
      </nav>

      <div class="flowcard side-collapse-y">
        <button class="quick-find-btn" @click="openLlmSettings" style="width: 100%; justify-content: center;">
          <el-icon><Setting /></el-icon>
          <span>全局模型设置</span>
        </button>
      </div>
    </aside>

    <el-dialog v-model="llmSettingsOpen" title="全局 AI 模型设置" width="500px">
      <el-form label-width="90px">
        <el-form-item label="API Base">
          <el-input v-model="llmForm.api_base" placeholder="http://127.0.0.1:3425/v1" clearable />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="llmForm.api_key" type="password" show-password placeholder="输入全局 API Key" clearable />
        </el-form-item>
        <el-form-item label="模型名称">
          <div style="display: flex; gap: 8px; width: 100%; align-items: center;">
            <el-select
              v-model="llmForm.model"
              filterable
              allow-create
              default-first-option
              placeholder="选择或输入模型名称"
              style="flex: 1;"
            >
              <el-option v-for="m in llmModelOptions" :key="m" :label="m" :value="m" />
            </el-select>
            <el-button
              :disabled="!canFetchLlmModels"
              :loading="llmModelsLoading"
              :title="canFetchLlmModels ? '从 API Base 获取可用模型列表' : '请先填写 API Base 和 API Key'"
              @click="fetchLlmModels"
            >
              获取模型
            </el-button>
          </div>
        </el-form-item>
        <el-form-item label="强推理模型">
          <el-select
            v-model="llmForm.strong_model"
            filterable
            allow-create
            clearable
            default-first-option
            placeholder="可选：脚本自愈/根因分析自动切换（留空复用主模型）"
            style="width: 100%;"
          >
            <el-option v-for="m in llmModelOptions" :key="m" :label="m" :value="m" />
          </el-select>
        </el-form-item>
        <el-form-item label="视觉模型">
          <el-select v-model="llmForm.vision_model" filterable allow-create clearable default-first-option
            placeholder="支持图片输入的模型；留空复用主模型" style="width:100%">
            <el-option v-for="m in llmModelOptions" :key="m" :label="m" :value="m" />
          </el-select>
        </el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="llmSettingsOpen = false">取消</el-button>
        <el-button type="primary" @click="saveLlmSettings">保存</el-button>
      </template>
    </el-dialog>

    <!-- ================= 主区域 ================= -->
    <div class="mainwrap">
      <header class="appbar">
        <div class="left">
          <router-link to="/" class="crumbhome" title="回到工作台首页">
            <el-icon><HomeFilled /></el-icon>
          </router-link>
          <template v-for="(c, idx) in breadcrumbs" :key="idx">
            <span class="crumbsep">/</span>
            <router-link v-if="c.to && !c.current" :to="c.to" class="crumblink">{{ c.label }}</router-link>
            <span v-else class="crumbnow">{{ c.label }}</span>
          </template>
        </div>
        <div class="right">
          <span v-if="!store.canWrite" class="readonly-badge" title="当前项目角色为只读成员，写操作按钮已自动置灰">
            <el-icon><Lock /></el-icon>
            <span>只读 ({{ store.currentRole }})</span>
          </span>
          <button class="cmd-trigger" title="全局功能与资产检索 (Cmd/Ctrl + K)" @click="commandPaletteOpen = true">
            <el-icon><Search /></el-icon>
            <span>搜索入口 / 编号</span>
            <kbd>⌘K</kbd>
          </button>
          <button class="theme-btn" :title="theme === 'dark' ? '切换至亮色主题' : '切换至未来科技暗色主题'" @click="toggleTheme">
            <el-icon><component :is="theme === 'dark' ? Sunny : Moon" /></el-icon>
            <span>{{ theme === 'dark' ? '暗色' : '亮色' }}</span>
          </button>
          <div class="langsw" :title="t('app.langSwitchTip')">
            <button class="langbtn" :class="{ on: lang === 'zh' }" @click="setLang('zh')">中</button>
            <span class="langsep">/</span>
            <button class="langbtn" :class="{ on: lang === 'en' }" @click="setLang('en')">EN</button>
          </div>
          <div class="health" :class="{ ok: store.healthOk }" :title="store.healthOk ? t('app.healthOkTip') : t('app.healthDownTip')">
            <span class="dot"></span>
            <span class="htext">{{ store.healthOk ? t('app.healthOk') : t('app.healthDown') }}</span>
          </div>
          <button class="ai-btn" @click="assistantOpen = true">
            <el-icon><MagicStick /></el-icon>
            <span>{{ t('app.aiAssistant') }}</span>
          </button>
          <el-dropdown trigger="click" @command="onUserCommand">
            <button class="userbtn">
              <span class="avatar">{{ (username || 'S').charAt(0).toUpperCase() }}</span>
              <span class="uname">{{ username || 'Steven' }}</span>
              <el-icon class="chev"><ArrowDown /></el-icon>
            </button>
            <template #dropdown>
              <el-dropdown-menu>
                <el-dropdown-item disabled>
                  <span class="ddrole">{{ store.currentRole === 'owner' ? t('app.owner') : store.currentRole }}</span>
                </el-dropdown-item>
                <el-dropdown-item divided command="logout">
                  <el-icon><SwitchButton /></el-icon> {{ t('app.logout') }}
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <!-- 3D 最近访问轨迹船坞：像浏览器页签一样一键切回刚看过的页面/用例/BUG -->
      <div v-if="recentTrail.length > 1" class="trail-dock-3d">
        <span class="td-label">足迹</span>
        <div class="td-items">
          <router-link
            v-for="item in recentTrail"
            :key="item.key"
            :to="item.fullPath"
            class="td-pill"
            :class="{ current: item.key === canonicalFootprintKey(route.path) }"
          >
            <span class="td-dot"></span>
            <span class="td-text">{{ item.title }}</span>
          </router-link>
        </div>
      </div>

      <main class="main" :key="route.fullPath + ':' + projectViewEpoch">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>

    <AiMasterDrawer v-model:visible="aiMasterOpen" :project-id="cid || 1" />
    <AssistantDrawer v-model="assistantOpen" :project-id="cid" :project-label="currentProjectLabel" />
    <EntityDrawerHost />
  </div>
  </el-config-provider>
</template>

<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePlatformStore } from './store'
import { api, clearSession, getToken } from './api'
import { ElMessage } from 'element-plus'
import { t, lang, setLang } from './i18n'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
import enLocale from 'element-plus/es/locale/lang/en'
import AssistantDrawer from './components/AssistantDrawer.vue'
import AiMasterDrawer from './components/AiMasterDrawer.vue'
import EntityDrawerHost from './components/EntityDrawerHost.vue'
import {
  activePageEntityTitle,
  buildBreadcrumbs,
  canonicalFootprintKey,
  commandPaletteOpen,
  footprintTabs,
  navStack,
} from './navigation'
import { Fold, Expand, HomeFilled, ArrowDown, Search, Sunny, Moon, MagicStick, SwitchButton, Monitor, Connection, Tickets, Grid, Coin, Promotion, Lock, TrendCharts, Warning, Share, DataAnalysis, Notebook, Tools, Odometer, DataLine, Aim, User, Document, Setting } from '@element-plus/icons-vue'

const store = usePlatformStore()
const elLocale = computed(() => (lang.value === 'en' ? enLocale : zhCn))
const route = useRoute(); const router = useRouter()
const cid = computed(() => store.currentId)
const assistantOpen = ref(false)
const aiMasterOpen = ref(false)
watch(()=>store.archivedProjectEpoch,()=>{
  aiMasterOpen.value=false
  assistantOpen.value=false
  commandPaletteOpen.value=false
})
const llmSettingsOpen = ref(false)
const llmForm = ref({ api_base: 'http://127.0.0.1:3425/v1', api_key: '', model: 'deepseek-v4.1-flash', strong_model: '', vision_model: '' })
const llmModelOptions = ref<string[]>(['deepseek-v4.1-flash', 'gpt-4o-mini', 'gpt-4o', 'deepseek-chat', 'deepseek-reasoner'])
const llmModelsLoading = ref(false)
const canFetchLlmModels = computed(() => Boolean(llmForm.value.api_base.trim() && llmForm.value.api_key.trim()))

function llmHeaders(): Record<string, string> {
  const headers: Record<string, string> = { 'Content-Type': 'application/json' }
  const token = getToken()
  if (token) headers['Authorization'] = 'Bearer ' + token
  return headers
}

async function openLlmSettings() {
  llmSettingsOpen.value = true
  try {
    const r = await fetch('/api/settings/llm/', { headers: llmHeaders() })
    const d = await r.json()
    if (d.config) {
      llmForm.value.api_base = d.config.api_base || llmForm.value.api_base
      llmForm.value.model = d.config.model || llmForm.value.model
      llmForm.value.strong_model = d.config.strong_model || ''
      llmForm.value.vision_model = d.config.vision_model || ''
      llmForm.value.api_key = ''
      if (llmForm.value.model && !llmModelOptions.value.includes(llmForm.value.model)) {
        llmModelOptions.value = [llmForm.value.model, ...llmModelOptions.value]
      }
    }
  } catch {}
}

async function fetchLlmModels() {
  if (!canFetchLlmModels.value) return
  llmModelsLoading.value = true
  try {
    const r = await fetch('/api/settings/llm/models/', {
      method: 'POST',
      headers: llmHeaders(),
      body: JSON.stringify({
        api_base: llmForm.value.api_base.trim(),
        api_key: llmForm.value.api_key.trim(),
      }),
    })
    const d = await r.json().catch(() => ({}))
    if (!r.ok || !d.ok) {
      ElMessage.error(d.error || `获取模型失败（HTTP ${r.status}）`)
      return
    }
    const list: string[] = Array.isArray(d.models) ? d.models : []
    if (!list.length) {
      ElMessage.warning('接口连接成功，但未返回任何可用模型')
      return
    }
    llmModelOptions.value = list
    if (!list.includes(llmForm.value.model)) {
      llmForm.value.model = list[0]
    }
    ElMessage.success(`成功获取 ${list.length} 个模型`)
  } catch (e: any) {
    ElMessage.error('获取模型失败：' + (e?.message || '网络异常'))
  } finally {
    llmModelsLoading.value = false
  }
}

async function saveLlmSettings() {
  try {
    const r = await fetch('/api/settings/llm/', {
      method: 'POST',
      headers: llmHeaders(),
      body: JSON.stringify({...llmForm.value,api_key:llmForm.value.api_key.trim()||undefined}),
    })
    if (!r.ok) {
      ElMessage.error(`保存失败（HTTP ${r.status}）`)
      return
    }
    ElMessage.success('全局 AI 模型设置已保存')
    llmSettingsOpen.value = false
  } catch (e: any) {
    ElMessage.error('保存失败：' + (e?.message || '网络异常'))
  }
}
// 悬停自动展开、移出平滑收拢（项目下拉弹层打开期间保持展开，避免误收拢）
const pointerInsideSide = ref(false)
const navExpanded = ref(false)
const projectSelectOpen = ref(false)
let navLeaveTimer: number | undefined
// Keep a failed project selector visible and clickable until the operator can retry.
const collapsed = computed(() => !navExpanded.value && !projectSelectOpen.value && !store.projectsError)

function clearNavLeaveTimer() {
  if (navLeaveTimer !== undefined) {
    window.clearTimeout(navLeaveTimer)
    navLeaveTimer = undefined
  }
}
function scheduleNavCollapse(delay = 140) {
  clearNavLeaveTimer()
  navLeaveTimer = window.setTimeout(() => {
    if (!pointerInsideSide.value && !projectSelectOpen.value) {
      navExpanded.value = false
    }
  }, delay)
}
function onSideEnter() {
  pointerInsideSide.value = true
  clearNavLeaveTimer()
  navExpanded.value = true
}
function onSideLeave() {
  pointerInsideSide.value = false
  if (!projectSelectOpen.value) scheduleNavCollapse(140)
}
function onProjectSelectVisibleChange(visible: boolean) {
  projectSelectOpen.value = visible
  if (visible) {
    clearNavLeaveTimer()
    navExpanded.value = true
  } else if (!pointerInsideSide.value) {
    scheduleNavCollapse(120)
  }
}

const username = ref(localStorage.getItem('platform_username') || '')
const currentProjectLabel = computed(() => {
  const p = store.projects.find((x: any) => x.id === store.currentId)
  return p ? `${p.key} · ${p.name}` : ''
})
const projectLabel = currentProjectLabel
const currentIdModel = computed({
  get: () => store.currentProject?.id ?? null,
  set: (v: number | null) => { if (v !== null) store.select(v) },
})
const projectViewEpoch = ref(0)

const PID = computed(() => store.currentId || 0)
// 导航项 label 全部走 t()：navGroups 是 computed，切换语言后自动重算（无需刷新）
const NAV_COLLAPSED_KEY = 'platform_nav_collapsed_groups'
const collapsedGroups = ref<Record<string, boolean>>(
  (() => {
    try {
      return JSON.parse(localStorage.getItem(NAV_COLLAPSED_KEY) || '{}')
    } catch {
      return {}
    }
  })(),
)

function isGroupCollapsed(step: string): boolean {
  return Boolean(collapsedGroups.value[step])
}

function toggleNavGroup(step: string) {
  collapsedGroups.value = {
    ...collapsedGroups.value,
    [step]: !collapsedGroups.value[step],
  }
  try {
    localStorage.setItem(NAV_COLLAPSED_KEY, JSON.stringify(collapsedGroups.value))
  } catch {
    /* ignore */
  }
}

const navGroups = computed(() => [
  {
    step: '1', title: t('nav.group.assets'),
    items: [
      { label: t('page.testmgmt'), icon: Document, path: `/test-mgmt/${PID.value}`, tint: 'indigo' },
      { label: t('page.discovery'), icon: Connection, path: `/discovery/${PID.value}`, tint: 'cyan' },
      { label: t('page.elements'), icon: Grid, path: `/elements/${PID.value}`, tint: 'violet' },
      { label: t('page.testdata'), icon: Coin, path: `/testdata/${PID.value}`, tint: 'amber' },
      { label: t('page.knowledge'), icon: Notebook, path: `/knowledge/${PID.value}`, tint: 'sky' },
    ],
  },
  {
    step: '2', title: t('nav.group.execute'),
    items: [
      { label: t('page.plans'), icon: Tickets, path: `/plans/${PID.value}`, tint: 'sky' },
      { label: t('page.pipeline'), icon: Promotion, path: `/pipeline/${PID.value}`, tint: 'indigo' },
      { label: t('page.security'), icon: Lock, path: `/security/${PID.value}`, tint: 'rose' },
      { label: t('page.perf'), icon: TrendCharts, path: `/perf/${PID.value}`, tint: 'amber' },
      { label: t('page.chaos'), icon: Warning, path: `/chaos/${PID.value}`, tint: 'orange' },
    ],
  },
  {
    step: '3', title: t('nav.group.conclusion'),
    items: [
      { label: t('page.matrix'), icon: Share, path: `/matrix/${PID.value}`, tint: 'teal' },
      { label: t('page.report'), icon: DataAnalysis, path: `/report/${PID.value}`, tint: 'green' },
      { label: t('page.capability'), icon: Odometer, path: `/capability/${PID.value}`, tint: 'violet' },
      { label: t('page.effectiveness'), icon: DataLine, path: `/effectiveness/${PID.value}`, tint: 'blue' },
      { label: t('page.benchmark'), icon: Aim, path: `/benchmark/${PID.value}`, tint: 'cyan' },
    ],
  },
  {
    step: '4', title: t('nav.group.governance'),
    items: [
      { label: t('page.iso'), icon: Document, path: `/iso/${PID.value}`, tint: 'slate' },
      { label: t('page.environment'), icon: Tools, path: `/environment/${PID.value}`, tint: 'amber' },
      { label: t('page.members'), icon: User, path: `/members/${PID.value}`, tint: 'slate' },
      { label: t('page.maintenance'), icon: Setting, path: `/maintenance/${PID.value}`, tint: 'amber' },
    ],
  },
])
const flowSteps = computed(() => [t('app.flow.1'), t('app.flow.2'), t('app.flow.3'), t('app.flow.4'), t('app.flow.5')])

const allGroupsCollapsed = computed(() =>
  navGroups.value.every((g) => isGroupCollapsed(g.step)),
)

function toggleAllNavGroups() {
  const nextVal = !allGroupsCollapsed.value
  const nextMap: Record<string, boolean> = {}
  for (const g of navGroups.value) nextMap[g.step] = nextVal
  collapsedGroups.value = nextMap
  try {
    localStorage.setItem(NAV_COLLAPSED_KEY, JSON.stringify(nextMap))
  } catch {
    /* ignore */
  }
}

watch(
  [() => route.path, PID],
  () => {
    for (const g of navGroups.value) {
      if (g.items.some((it) => isActive(it.path)) && isGroupCollapsed(g.step)) {
        collapsedGroups.value = { ...collapsedGroups.value, [g.step]: false }
        try {
          localStorage.setItem(NAV_COLLAPSED_KEY, JSON.stringify(collapsedGroups.value))
        } catch {
          /* ignore */
        }
        break
      }
    }
  },
  { immediate: true },
)

// 路径 → i18n key。页面名走 t()，所以顶栏面包屑随语言切换。
const TITLES: Record<string, string> = {
  '/': 'page.workbench', '/discovery': 'page.discovery', '/elements': 'page.elements', '/testdata': 'page.testdata',
  '/test-mgmt': 'page.testmgmt',
  '/plans': 'page.plans', '/pipeline': 'page.pipeline', '/security': 'page.security', '/perf': 'page.perf',
  '/chaos': 'page.chaos', '/matrix': 'page.matrix', '/report': 'page.report',
  '/knowledge': 'page.knowledge', '/environment': 'page.environment', '/capability': 'page.capability',
  '/effectiveness': 'page.effectiveness', '/benchmark': 'page.benchmark', '/members': 'page.members', '/iso': 'page.iso',
  '/maintenance': 'page.maintenance', '/requirement': 'page.requirement', '/testcase': 'page.testcase',
  '/defect': 'page.defect', '/code': 'page.code',
}
const pageName = computed(() => {
  const key = '/' + (route.path.split('/')[1] || '')
  const mapped = TITLES[key] || TITLES[route.path] || 'page.workbench'
  return mapped.startsWith('page.') ? t(mapped) : mapped  // 允许直接写中文（未覆盖 i18n 的新页面）
})

const recentTrail = computed(() => footprintTabs.value)
const breadcrumbs = computed(() =>
  buildBreadcrumbs(route.path, PID.value, currentProjectLabel.value, activePageEntityTitle.value || pageName.value)
)

const theme = ref<'dark' | 'light'>((localStorage.getItem('platform_theme') as 'dark' | 'light') || 'dark')
function applyTheme(val: 'dark' | 'light') {
  document.documentElement.setAttribute('data-theme', val)
  localStorage.setItem('platform_theme', val)
}
function toggleTheme() {
  theme.value = theme.value === 'dark' ? 'light' : 'dark'
  applyTheme(theme.value)
}
applyTheme(theme.value)
function isActive(path: string) {
  if (path === '/') return route.path === '/'
  const head = '/' + (route.path.split('/')[1] || '')
  return head === '/' + (path.split('/')[1] || '')
}
const projectScopedHeads = new Set([
  'matrix', 'report', 'discovery', 'elements', 'testdata', 'test-mgmt', 'plans',
  'security', 'perf', 'chaos', 'pipeline', 'knowledge', 'environment',
  'capability', 'effectiveness', 'benchmark', 'members', 'iso', 'maintenance',
])
function projectRoute(targetId: number) {
  const segs = route.path.split('/').filter(Boolean)
  if (segs.length < 2 || !projectScopedHeads.has(segs[0])) return null
  const tail = segs.slice(2).join('/')
  return `/${segs[0]}/${targetId}${tail ? `/${tail}` : ''}`
}
function onSwitch(newProjectId?: number) {
  const targetId = newProjectId || store.currentId
  if (!targetId || !store.projects.some(p => p.id === targetId) || route.path === '/') return
  router.push(projectRoute(targetId) || '/')
}
function reconcileProjectRoute() {
  if (!store.projectsLoaded || !store.projects.length || route.path === '/login' || route.path === '/onboarding') return
  const routeId = Number(route.params.projectId)
  if (!routeId) return
  if (store.projects.some(p => p.id === routeId)) {
    if (routeId !== store.currentId) store.select(routeId, false)
  } else if (store.currentId) {
    const destination = projectRoute(store.currentId)
    if (destination && destination !== route.path) router.replace(destination)
  }
}
async function retryProjects() {
  try {
    await store.loadProjects()
    await store.checkHealth()
    reconcileProjectRoute()
    if (!store.projects.length) router.replace('/onboarding')
    else projectViewEpoch.value++
  } catch { /* visible store error, do not pretend there are zero projects */ }
}
function onUserCommand(cmd: string) { if (cmd === 'logout') logout() }
watch(() => route.path, () => { username.value = localStorage.getItem('platform_username') || '' })
async function logout() {
  try { await api.authLogout() } catch { /* 令牌已失效时直接清理 */ }
  clearSession()
  store.resetSessionState()
  router.push('/login')
}
watch(
  () => route.path,
  async (p) => {
    if (p === '/login') return
    if (getToken() && !store.projectsLoaded) {
      try {
        await store.loadProjects()
      } catch {
        /* ignore */
      }
    }
    if (store.projectsLoaded) {
      reconcileProjectRoute()
      if (store.projects.length === 0 && p !== '/onboarding') {
        router.replace('/onboarding')
      } else if (store.projects.length > 0 && p === '/onboarding') {
        router.replace('/')
      }
    }
  },
  { immediate: true },
)

onMounted(async () => {
  await store.checkHealth()
  try { await store.loadProjects(); reconcileProjectRoute() } catch { /* store keeps the visible retry state */ }
  // 首次进入、项目数 > 0 时给一次轻提示，告诉新手从哪开始
  if (store.projects.length && !sessionStorage.getItem('platform_hint_seen')) {
    sessionStorage.setItem('platform_hint_seen', '1')
  }
})
onBeforeUnmount(() => {
  clearNavLeaveTimer()
})
</script>

<style scoped>
.shell {
  position: relative;
  height: var(--app-vh, 100vh); display: flex; gap: 12px;
  padding: 12px; overflow: hidden;
  background: transparent;
}

/* ---------------- 极光环境层 ---------------- */
.app-ambient { position: fixed; inset: 0; z-index: 0; pointer-events: none; overflow: hidden; }
.amb { position: absolute; border-radius: 50%; filter: blur(90px); opacity: .5; will-change: transform; }
.amb-a {
  width: 640px; height: 640px; left: -16%; top: -24%;
  background: radial-gradient(circle, rgba(52, 211, 153, .32), transparent 66%);
  animation: auroraA 24s ease-in-out infinite;
}
.amb-b {
  width: 560px; height: 560px; right: -12%; top: -14%;
  background: radial-gradient(circle, rgba(163, 230, 53, .22), transparent 66%);
  animation: auroraB 28s ease-in-out infinite;
}
.amb-c {
  width: 620px; height: 620px; left: 32%; bottom: -34%;
  background: radial-gradient(circle, rgba(34, 211, 238, .16), transparent 68%);
  animation: auroraC 32s ease-in-out infinite;
}
[data-theme="light"] .amb { opacity: .38; }

/* ---------------- 侧边栏：悬浮玻璃舱（悬停自动展开 / 移出平滑收拢） ---------------- */
.side {
  --ease-side: cubic-bezier(.22, 1, .36, 1);
  position: relative; z-index: 30; flex-shrink: 0;
  width: 264px;
  background:
    radial-gradient(420px 240px at 18% 0%, rgba(52, 211, 153, .10), transparent 70%),
    var(--surface);
  display: flex; flex-direction: column;
  padding: 18px 12px 16px;
  height: 100%; overflow: hidden;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-xl);
  box-shadow: var(--shadow-sm);
  backdrop-filter: var(--glass-blur);
  -webkit-backdrop-filter: var(--glass-blur);
  will-change: width;
  transition:
    width .32s var(--ease-side),
    padding .32s var(--ease-side),
    box-shadow .28s var(--ease-side),
    background .2s var(--ease);
}
.side:not(.rail) {
  box-shadow: var(--shadow-md);
}
.side::after {
  content: ''; position: absolute; top: -1px; left: 22px; right: 22px; height: 1px; pointer-events: none;
  background: linear-gradient(90deg, transparent, rgba(52, 211, 153, .7), transparent);
  opacity: .8;
}
.side.rail { width: 76px; padding: 18px 10px; }
.brandrow {
  display: flex; align-items: center; gap: 9px; padding: 0 6px; min-height: 32px;
  overflow: hidden;
  transition: padding .32s var(--ease-side), gap .32s var(--ease-side);
}
.side.rail .brandrow { padding: 0 12px; gap: 0; }
.logo {
  position: relative; width: 30px; height: 30px; border-radius: 10px; flex-shrink: 0;
  background: var(--brand-grad);
  color: #04140d; display: grid; place-items: center;
  box-shadow: 0 6px 18px -6px rgba(52, 211, 153, .8), inset 0 1px 0 rgba(255, 255, 255, .5);
  transition: transform var(--dur) var(--ease-spring), box-shadow var(--dur) var(--ease);
}
.logo::after {
  content: ''; position: absolute; inset: -4px; border-radius: 13px; pointer-events: none;
  border: 1px solid rgba(52, 211, 153, .35);
  opacity: 0; transform: scale(.86);
  transition: opacity var(--dur) var(--ease), transform var(--dur) var(--ease-out);
}
.brandrow:hover .logo { transform: rotate(-6deg) scale(1.06); box-shadow: 0 8px 24px -6px rgba(52, 211, 153, .95); }
.brandrow:hover .logo::after { opacity: 1; transform: scale(1); }
.brandtext { min-width: 0; flex: 1; overflow: hidden; }
.brand { font-size: 14.5px; font-weight: 700; letter-spacing: -.02em; line-height: 1.2; white-space: nowrap; }
.brandsub { display: flex; align-items: center; gap: 5px; font-size: 10.5px; color: var(--ink-3); margin-top: 2px; white-space: nowrap; }
.brand-live {
  width: 5px; height: 5px; border-radius: 50%; background: var(--brand); flex-shrink: 0;
  box-shadow: 0 0 0 0 rgba(52, 211, 153, .5); animation: pulseDot 2.4s ease infinite;
}

/* 渐变显隐动画：文字与次级控件随侧栏宽度同步淡入/淡出滑动，无突兀闪现 */
.side-fade {
  opacity: 1;
  max-width: 220px;
  transform: translateX(0);
  overflow: hidden;
  white-space: nowrap;
  transition:
    opacity .22s ease .05s,
    transform .28s var(--ease-side) .03s,
    max-width .32s var(--ease-side);
}
.side.rail .side-fade {
  opacity: 0;
  max-width: 0;
  transform: translateX(-6px);
  pointer-events: none;
  transition:
    opacity .14s ease,
    transform .2s var(--ease-side),
    max-width .28s var(--ease-side);
}
.side-collapse-y {
  flex-shrink: 0;
  overflow: hidden;
  opacity: 1;
  transform: translateY(0);
  transition:
    opacity .22s ease .04s,
    transform .28s var(--ease-side),
    max-height .32s var(--ease-side),
    min-height .32s var(--ease-side),
    margin .32s var(--ease-side),
    padding .32s var(--ease-side),
    border-color .22s ease;
}
.side.rail .side-collapse-y {
  opacity: 0;
  max-height: 0 !important;
  min-height: 0 !important;
  margin-top: 0 !important;
  margin-bottom: 0 !important;
  padding-top: 0 !important;
  padding-bottom: 0 !important;
  border-width: 0 !important;
  border-color: transparent !important;
  transform: translateY(-4px);
  pointer-events: none;
  transition:
    opacity .14s ease,
    transform .2s var(--ease-side),
    max-height .28s var(--ease-side),
    min-height .28s var(--ease-side),
    margin .28s var(--ease-side),
    padding .28s var(--ease-side),
    border-color .14s ease;
}

.project-slot { position: relative; flex-shrink: 0; }
.projectbox { margin: 16px 4px 2px; max-height: 220px; }
.plabel { font-size: 10.5px; color: var(--ink-3); font-weight: 600; letter-spacing: .01em; margin: 0 4px 6px; white-space: nowrap; }
.pswitch { width: 100%; }
.pswitch :deep(.el-select__wrapper) {
  box-shadow: 0 0 0 1px var(--line) !important;
  background: var(--surface-2) !important; border-radius: 8px !important; min-height: 32px;
  font-size: 13px;
}
.optrow { display: flex; align-items: center; gap: 8px; }
.optkey { font-size: 10.5px; font-weight: 700; color: var(--brand); background: var(--brand-soft); padding: 0 5px; border-radius: 4px; }
.newproj {
  margin-top: 8px; width: 100%; border: none; background: var(--brand-soft); color: var(--brand-ink);
  border-radius: 8px; padding: 7px; font-size: 12px; cursor: pointer; transition: background .15s var(--ease);
}
.project-error { margin-top: 8px; font-size: 11px; line-height: 1.4; color: #ffb3b3; overflow-wrap: anywhere; }
.project-error .newproj { margin-top: 4px; }
.newproj.hint { cursor: default; text-align: center; font-size: 11.5px; color: var(--ink-3); background: var(--fill-2); }
.raildot {
  margin: 0 auto; max-height: 0; height: 34px; width: 34px; border-radius: 10px; display: grid; place-items: center;
  background: var(--surface); color: var(--ink-3); font-weight: 700;
  border: 1px solid transparent; box-shadow: none;
  opacity: 0; transform: scale(.86); overflow: hidden; pointer-events: none;
  transition:
    opacity .14s ease,
    transform .24s var(--ease-side),
    max-height .28s var(--ease-side),
    margin .28s var(--ease-side),
    border-color .2s ease;
}
.side.rail .raildot {
  margin: 14px auto 4px; max-height: 34px; opacity: 1; transform: scale(1); pointer-events: auto;
  border-color: var(--line-soft); box-shadow: var(--shadow-xs);
  transition:
    opacity .22s ease .08s,
    transform .28s var(--ease-side) .06s,
    max-height .32s var(--ease-side),
    margin .32s var(--ease-side),
    border-color .2s ease;
}
.side.rail .raildot.on { color: var(--brand-ink); border-color: rgba(52, 211, 153, .28); box-shadow: var(--glow-brand); }

.nav { margin-top: 6px; display: flex; flex-direction: column; gap: 2px; flex: 1; min-height: 0; overflow-y: auto; overflow-x: hidden; padding-right: 2px; }
.navgroup {
  flex-shrink: 0;
  display: flex; align-items: center; gap: 6px;
  font-size: 10.5px; color: var(--ink-3); font-weight: 700; letter-spacing: .10em; text-transform: uppercase;
  margin: 18px 8px 6px; max-height: 44px; white-space: nowrap;
}
.gstep {
  min-width: 17px; height: 17px; padding: 0 4px; border-radius: 5px; display: grid; place-items: center;
  background: var(--fill-2); color: var(--ink-3); font-size: 9.5px; font-weight: 750;
  border: 1px solid var(--line-soft);
}
.navgroup-rail {
  flex-shrink: 0;
  height: 0; opacity: 0; margin: 0 8px; background: var(--line-soft);
  transition: height .24s var(--ease-side), margin .28s var(--ease-side), opacity .18s ease;
}
.side.rail .navgroup-rail { height: 1px; opacity: 1; margin: 9px 8px; }
.nav-home { margin-bottom: 2px; }
.nav-divider {
  flex-shrink: 0;
  height: 1px; background: var(--line-soft); margin: 8px 8px 10px; opacity: 1;
  transition: margin .28s var(--ease-side), opacity .22s ease;
}
.side.rail .nav-divider { margin: 6px 8px; opacity: .75; }
.navitem {
  flex-shrink: 0;
  position: relative; display: flex; align-items: center; justify-content: flex-start; gap: 10px;
  padding: 5px 9px; border-radius: 11px; color: var(--ink-2); min-height: 36px;
  font-size: 13.5px; font-weight: 500; text-decoration: none;
  border: 1px solid transparent; overflow: hidden;
  transition:
    padding .32s var(--ease-side),
    gap .32s var(--ease-side),
    background var(--dur-fast) var(--ease),
    color var(--dur-fast) var(--ease),
    transform var(--dur-fast) var(--ease-out),
    border-color var(--dur-fast) var(--ease),
    box-shadow var(--dur) var(--ease);
}
.tile {
  width: 27px; height: 27px; border-radius: 9px; flex-shrink: 0;
  display: grid; place-items: center;
  transition: transform var(--dur) var(--ease-spring), box-shadow var(--dur) var(--ease), background var(--dur) var(--ease);
}
.navitem .ni { font-size: 14px; transition: color var(--dur-fast) var(--ease), transform var(--dur) var(--ease-spring); }
.navitem:hover { background: var(--fill-2); color: var(--ink); transform: translateX(2px); border-color: var(--line-soft); }
.navitem:hover .tile { transform: scale(1.09) rotate(-4deg); }
.navitem:hover .ni { transform: scale(1.06); }
.navitem.active {
  background: var(--brand-grad-soft);
  color: var(--brand-ink); font-weight: 680;
  border-color: rgba(52, 211, 153, .24);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .35), 0 6px 18px -14px rgba(52, 211, 153, .9);
}
.navitem.active .tile {
  background: var(--brand-grad);
  color: #04140d; box-shadow: 0 5px 14px -5px rgba(52, 211, 153, .95), inset 0 1px 0 rgba(255, 255, 255, .45);
}
.navitem.active .ni { color: #04140d; }

/* 导航图标统一为单色金属质感，激活时由品牌渐变接管 */
.navitem:not(.active) .tile {
  background: var(--fill-2);
  color: var(--ink-3);
  border: 1px solid var(--line-soft);
}
.navitem:not(.active):hover .tile {
  background: var(--brand-soft);
  color: var(--brand-ink);
  border-color: color-mix(in srgb, var(--brand) 26%, transparent);
}
.navitem .nl { white-space: nowrap; }
.nbadge {
  margin-left: auto; font-size: 10.5px; background: var(--brand-soft); color: var(--brand-ink);
  border-radius: 99px; padding: 1px 7px; font-weight: 700;
  border: 1px solid rgba(52, 211, 153, .16);
}
.side.rail .navitem { padding: 5px 12px; gap: 0; }
.side.rail .navitem .ni { font-size: 16px; }
.navhint { font-size: 12px; color: var(--ink-3); line-height: 1.55; padding: 8px 10px; max-height: 80px; }

.flowcard {
  margin-top: 14px; padding: 10px; border-radius: var(--r-md); max-height: 76px;
  background: var(--brand-grad-soft);
  border: 1px solid rgba(52, 211, 153, .16);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .28);
}
.flowtitle { font-size: 10.5px; font-weight: 600; color: var(--ink-3); letter-spacing: .01em; margin-bottom: 7px; }
.flowstep { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.flowstep li { display: flex; align-items: center; gap: 7px; font-size: 12px; color: var(--ink-2); }
.fnum {
  width: 15px; height: 15px; border-radius: 50%; display: grid; place-items: center;
  background: rgba(120,120,128,.14); color: var(--ink-3); font-size: 9.5px; font-weight: 700;
}
.flowstep li.done .fnum { background: var(--brand-grad); color: #04140d; box-shadow: 0 3px 10px -3px rgba(52, 211, 153, .8); }

/* ---------------- 主区域 ---------------- */
.mainwrap {
  position: relative; z-index: 1;
  flex: 1; min-width: 0; height: 100%;
  display: flex; flex-direction: column; overflow: hidden;
  border: 1px solid var(--line-soft);
  border-radius: var(--r-xl);
  background: color-mix(in srgb, var(--surface) 52%, transparent);
  box-shadow: var(--shadow-sm);
}
.appbar {
  position: relative; z-index: 20; flex-shrink: 0;
  height: 56px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 22px; gap: 16px;
  background: color-mix(in srgb, var(--bg-glass) 82%, transparent);
  backdrop-filter: saturate(180%) blur(24px);
  -webkit-backdrop-filter: saturate(180%) blur(24px);
  border-bottom: 1px solid var(--line-soft);
}
.appbar::after {
  content: ''; position: absolute; left: 22px; right: 22px; bottom: -1px; height: 1px; pointer-events: none;
  background: linear-gradient(90deg, rgba(52, 211, 153, .55), rgba(163, 230, 53, .22), transparent 68%);
  opacity: .7;
}
.appbar .left { display: flex; align-items: center; gap: 7px; min-width: 0; flex: 1 1 auto; overflow: hidden; font-size: 13px; }
.crumbhome {
  width: 26px; height: 26px; border-radius: 6px; display: grid; place-items: center;
  color: var(--ink-3); cursor: pointer; transition: background .15s var(--ease), color .15s var(--ease);
}
.crumbhome:hover { background: var(--fill); color: var(--ink); }
.crumbsep { color: var(--ink-4); }
.crumblink {
  color: var(--ink-2);
  font-weight: 500;
  white-space: nowrap;
  padding: 2px 6px;
  border-radius: 5px;
  transition: background .14s var(--ease), color .14s var(--ease);
}
.crumblink:hover {
  background: var(--brand-soft);
  color: var(--brand);
  opacity: 1;
}
.crumbnow { font-weight: 600; color: var(--ink); white-space: nowrap; letter-spacing: -.01em; max-width: 280px; overflow: hidden; text-overflow: ellipsis; }
.quick-find-btn {
  margin-top: 8px;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 7px;
  padding: 6px 10px;
  border-radius: 9px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
  transition: all var(--dur-fast) var(--ease);
}
.quick-find-btn:hover {
  border-color: rgba(52, 211, 153, .45);
  color: var(--ink);
  background: var(--brand-soft);
  transform: translateY(-1px);
  box-shadow: 0 8px 18px -14px rgba(52, 211, 153, .9);
}
.quick-find-btn:hover .el-icon { transform: scale(1.12) rotate(-6deg); }
.quick-find-btn .el-icon { transition: transform var(--dur) var(--ease-spring); }
.quick-find-btn kbd, .cmd-trigger kbd {
  margin-left: auto;
  font-size: 10.5px;
  padding: 1px 5px;
  border-radius: 5px;
  background: var(--fill);
  color: var(--ink-3);
  font-family: var(--el-font-family);
  border: 1px solid var(--line-soft);
}
.cmd-trigger, .theme-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 30px;
  padding: 0 11px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  backdrop-filter: blur(12px);
  transition: all var(--dur-fast) var(--ease);
}
.cmd-trigger:hover, .theme-btn:hover {
  border-color: rgba(52, 211, 153, .45);
  color: var(--ink);
  background: var(--surface);
  transform: translateY(-1px);
  box-shadow: 0 8px 18px -14px rgba(52, 211, 153, .9);
}
.theme-btn .el-icon { transition: transform var(--dur-slow) var(--ease-spring); }
.theme-btn:hover .el-icon { transform: rotate(28deg) scale(1.1); }
.readonly-badge {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border-radius: 99px;
  background: var(--warn-soft);
  color: var(--warn-ink);
  border: 1px solid rgba(245, 158, 11, .35);
  font-size: 11.5px;
  font-weight: 600;
}
/* 3D 侧栏高频快捷发射舱 */
.launchpad-3d {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 6px;
  margin-top: 8px;
}
.lp-key {
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 7px 8px;
  border-radius: 9px;
  font-size: 12px;
  font-weight: 600;
  color: var(--ink);
  background: var(--surface-2);
  border: 1px solid var(--line);
  box-shadow: 0 3px 0 -1px rgba(0, 0, 0, .28), inset 0 1px 0 rgba(255, 255, 255, .14);
  transition: transform .15s var(--ease), box-shadow .15s var(--ease), border-color .15s var(--ease);
}
.lp-key:hover {
  transform: translateY(-1.5px);
  border-color: var(--brand);
  opacity: 1;
}
.lp-key.on {
  background: var(--brand-soft);
  border-color: var(--brand);
  color: var(--brand);
}
.lp-cyan .el-icon { color: #22d3ee; }
.lp-violet .el-icon { color: #a78bfa; }
.lp-teal .el-icon { color: #2dd4bf; }
.lp-emerald .el-icon { color: #34d399; }

/* 顶栏 最近访问轨迹条 */
.trail-dock-3d {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 7px 22px;
  background: color-mix(in srgb, var(--surface-2) 55%, transparent);
  border-bottom: 1px solid var(--line-soft);
  font-size: 12px;
  overflow-x: auto;
}
.td-label {
  font-size: 10px;
  font-weight: 750;
  text-transform: uppercase;
  letter-spacing: .09em;
  color: var(--ink-3);
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--fill);
  flex-shrink: 0;
}
.td-items {
  display: flex;
  align-items: center;
  gap: 6px;
  min-width: 0;
}
.td-pill {
  flex-shrink: 0;
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 8px;
  background: var(--surface);
  border: 1px solid var(--line-soft);
  color: var(--ink-2);
  font-size: 12px;
  white-space: nowrap;
  transition: all var(--dur-fast) var(--ease);
}
.td-pill:hover {
  border-color: rgba(52, 211, 153, .4);
  color: var(--ink);
  transform: translateY(-2px);
  opacity: 1;
  box-shadow: 0 8px 18px -14px rgba(52, 211, 153, .9);
}
.td-pill.current {
  border-color: rgba(52, 211, 153, .3);
  background: var(--brand-grad-soft);
  color: var(--brand-ink);
  font-weight: 650;
}
.td-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--ink-4);
}
.td-pill.current .td-dot {
  background: var(--brand);
  box-shadow: 0 0 7px var(--brand);
}
.td-text {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.appbar .right { display: flex; align-items: center; gap: 10px; }
.health {
  display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3);
  padding: 4px 10px; border-radius: 99px; background: var(--fill-2); cursor: default;
  border: 1px solid var(--line-soft);
}
.health .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--danger); }
.health.ok { color: var(--ok-ink); background: var(--ok-soft); border-color: rgba(52, 211, 153, .18); }
.health.ok .dot { background: var(--ok); animation: pulseDot 2.6s ease infinite; }
.htext { font-weight: 550; }
/* 语言切换：中 / EN，点击即时切换，不刷新页面 */
.langsw {
  display: flex; align-items: center; gap: 2px; height: 30px; padding: 0 5px;
  border-radius: 99px; background: var(--fill-2); font-size: 11.5px;
  border: 1px solid var(--line-soft);
}
.langbtn {
  border: none; background: transparent; cursor: pointer; padding: 2px 6px; border-radius: 7px;
  color: var(--ink-3); font-size: 11.5px; font-weight: 650; font-family: inherit;
  transition: background var(--dur-fast) var(--ease), color var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease);
}
.langbtn:hover { background: var(--fill); color: var(--ink); }
.langbtn.on { background: var(--surface); color: var(--brand-ink); box-shadow: 0 1px 3px rgba(0, 0, 0, .14), 0 0 0 1px rgba(52, 211, 153, .16); }
.langsep { color: var(--ink-4); font-size: 10.5px; }
.ai-btn {
  position: relative; overflow: hidden;
  display: flex; align-items: center; gap: 5px; height: 30px; padding: 0 13px;
  border-radius: 99px; border: none; cursor: pointer; font-size: 12.5px; font-weight: 660;
  color: #04140d; background: var(--brand-grad);
  box-shadow: 0 6px 18px -8px rgba(52, 211, 153, .85), inset 0 1px 0 rgba(255, 255, 255, .4);
  transition: filter var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease-out), box-shadow var(--dur) var(--ease);
}
.ai-btn::after {
  content: ''; position: absolute; top: -60%; bottom: -60%; left: -40%; width: 36%;
  background: linear-gradient(100deg, transparent, rgba(255, 255, 255, .62), transparent);
  transform: translateX(-180%) skewX(-18deg);
}
.ai-btn:hover { filter: brightness(1.07); transform: translateY(-1px); box-shadow: 0 10px 24px -8px rgba(52, 211, 153, .95); }
.ai-btn:hover::after { animation: sheen .8s var(--ease-out); }
.ai-btn:active { transform: scale(.96); }
.ai-btn .el-icon { animation: floatY 3.6s ease-in-out infinite; }
.userbtn {
  display: flex; align-items: center; gap: 7px; height: 32px; padding: 0 8px 0 3px;
  border-radius: 99px; border: 1px solid transparent; background: transparent; cursor: pointer;
  transition: background var(--dur-fast) var(--ease), border-color var(--dur-fast) var(--ease), transform var(--dur-fast) var(--ease);
}
.userbtn:hover { background: var(--fill-2); border-color: var(--line-soft); transform: translateY(-1px); }
.avatar {
  width: 27px; height: 27px; border-radius: 50%; display: grid; place-items: center;
  background: var(--brand-grad); color: #04140d;
  font-size: 12px; font-weight: 750;
  box-shadow: inset 0 .5px 0 rgba(255,255,255,.5), 0 3px 10px -4px rgba(52, 211, 153, .8);
}
.uname { font-size: 13px; font-weight: 600; color: var(--ink); }
.chev { font-size: 10px; color: var(--ink-4); transition: transform var(--dur) var(--ease-spring); }
.userbtn:hover .chev { transform: translateY(1px); }
.ddrole { font-size: 12px; color: var(--ink-3); }

.main {
  flex: 1; min-height: 0; overflow-y: auto; overflow-x: hidden;
  padding: 28px 34px 64px; min-width: 0;
  position: relative;
  scroll-behavior: smooth;
}
.main > * { width: 100%; }
.nav-head-bar { display: flex; align-items: center; justify-content: space-between; margin: 4px 4px 8px; padding: 0; max-height: 36px; white-space: nowrap; }
.nav-head-label {
  display: inline-flex; align-items: center; gap: 6px;
  font-size: 10.5px; font-weight: 750; color: var(--ink-3); letter-spacing: .10em; text-transform: uppercase;
}
.nav-head-label::before {
  content: ''; width: 5px; height: 5px; border-radius: 50%; background: var(--brand);
  box-shadow: 0 0 8px var(--brand);
}
.nav-toggle-all-btn {
  border: 1px solid var(--line-soft); background: var(--surface-2); color: var(--ink-2);
  font-size: 11px; font-weight: 600; padding: 3px 9px; border-radius: 999px;
  cursor: pointer; transition: all var(--dur-fast) var(--ease);
}
.nav-toggle-all-btn:hover { border-color: rgba(52, 211, 153, .4); color: var(--brand-ink); background: var(--brand-soft); transform: translateY(-1px); }

.navgroup-toggle {
  flex-shrink: 0; min-height: 38px; box-sizing: border-box;
  cursor: pointer; user-select: none; display: flex; align-items: center; gap: 9px;
  margin: 6px 0 3px !important; padding: 7px 10px !important; border-radius: 12px;
  font-size: 12.5px !important; font-weight: 700 !important; color: var(--ink) !important;
  border: 1px solid transparent;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .32);
  transition:
    opacity .22s ease .04s,
    max-height .32s var(--ease-side),
    min-height .32s var(--ease-side),
    margin .32s var(--ease-side),
    padding .32s var(--ease-side),
    transform var(--dur-fast) var(--ease-out),
    box-shadow var(--dur) var(--ease),
    filter var(--dur-fast) var(--ease),
    border-color .22s ease;
}
.navgroup-toggle:hover {
  transform: translateY(-1px); filter: saturate(1.15);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, .4), 0 8px 20px -16px rgba(15, 30, 22, .8);
}
.navgroup-toggle .gstep {
  width: 22px !important; height: 22px !important; font-size: 11.5px !important; font-weight: 800;
  border-radius: 7px !important; display: inline-grid; place-items: center; flex-shrink: 0;
  background: var(--surface); color: var(--ink);
  box-shadow: 0 1px 3px rgba(15, 30, 22, .10), inset 0 1px 0 rgba(255, 255, 255, .5);
}
.ng-c-1, .ng-c-2, .ng-c-3, .ng-c-4, .ng-c-5 {
  background: var(--fill-2);
  border-color: var(--line-soft);
}
.navgroup-toggle.is-open .gstep {
  background: var(--brand-soft);
  color: var(--brand-ink);
  box-shadow: inset 0 0 0 1px color-mix(in srgb, var(--brand) 20%, transparent);
}
.gtitle { flex: 1; letter-spacing: -.01em; }
.gchev { margin-left: auto; font-size: 12px; color: var(--ink-2); transition: transform var(--dur) var(--ease-spring), color var(--dur-fast) var(--ease); }
.gchev.is-open { transform: rotate(90deg); }
.navgroup-toggle:hover .gchev { color: var(--brand-ink); transform: translateX(2px); }
.navgroup-toggle:hover .gchev.is-open { transform: translateX(2px) rotate(90deg); }

/* 当前激活导航项：信号绿呼吸光，克制但可感知 */
@keyframes activePulse {
  0%, 100% { box-shadow: inset 0 1px 0 rgba(255, 255, 255, .32), 0 6px 18px -15px rgba(52, 211, 153, .9); }
  50% { box-shadow: inset 0 1px 0 rgba(255, 255, 255, .40), 0 9px 26px -14px rgba(52, 211, 153, .75); }
}
.navitem.active {
  position: relative; z-index: 1;
  animation: activePulse 4s ease-in-out infinite;
}
.appbar { gap: 10px; }
.appbar > *:first-child { min-width: 0; overflow: hidden; white-space: nowrap; text-overflow: ellipsis; }
.appbar > *:last-child { flex-shrink: 0; display: flex; align-items: center; gap: 6px; flex-wrap: nowrap; }
.appbar button, .appbar .ai-btn, .appbar .userbtn, .appbar .pill, .appbar .status {
  white-space: nowrap !important;
  flex-shrink: 0 !important;
}
/* 保持全局等比例缩放，不在窄窗口破坏原有桌面布局 */
@media (prefers-reduced-motion: reduce) {
  .side, .brandrow, .side-fade, .side-collapse-y, .raildot, .navitem, .navgroup-toggle, .navgroup-rail, .nav-divider {
    transition-duration: .01ms !important;
    transition-delay: 0ms !important;
  }
}
</style>
