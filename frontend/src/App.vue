<template>
  <router-view v-if="route.path === '/login'" />
  <div class="shell" v-else>
    <!-- ================= 侧边栏 ================= -->
    <aside class="side" :class="{ rail: collapsed }">
      <div class="brandrow">
        <div class="logo"><el-icon :size="19"><CircleCheckFilled /></el-icon></div>
        <div v-if="!collapsed" class="brandtext">
          <div class="brand">{{ t('app.brand') }}</div>
          <div class="brandsub">{{ t('app.brandsub') }}</div>
        </div>
        <button class="collapse-btn" :title="collapsed ? t('app.expand') : t('app.collapse')" @click="toggleCollapse">
          <el-icon><component :is="collapsed ? Expand : Fold" /></el-icon>
        </button>
      </div>

      <!-- 项目切换：这是全局作用域，必须一眼看到 -->
      <div class="projectbox" v-if="!collapsed">
        <div class="plabel">{{ t('app.currentProject') }}</div>
        <el-select v-model="currentIdModel" :placeholder="t('app.selectProject')" class="pswitch" @change="onSwitch"
                   :disabled="!store.projects.length">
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
        <!-- 3D 高频直达发射舱：不用翻菜单，最高频 4 大场景一键直达 -->
        <div v-if="PID" class="launchpad-3d">
          <router-link :to="`/pipeline/${PID}`" class="lp-key lp-cyan" :class="{ on: isActive(`/pipeline/${PID}`) }">
            <el-icon><Promotion /></el-icon><span>全流程测试</span>
          </router-link>
          <router-link :to="`/plans/${PID}`" class="lp-key lp-violet" :class="{ on: isActive(`/plans/${PID}`) }">
            <el-icon><Tickets /></el-icon><span>测试计划</span>
          </router-link>
          <router-link :to="`/matrix/${PID}`" class="lp-key lp-teal" :class="{ on: isActive(`/matrix/${PID}`) }">
            <el-icon><Share /></el-icon><span>追溯矩阵</span>
          </router-link>
          <router-link :to="`/report/${PID}`" class="lp-key lp-emerald" :class="{ on: isActive(`/report/${PID}`) }">
            <el-icon><DataAnalysis /></el-icon><span>质量报告</span>
          </router-link>
        </div>
        <div v-if="!store.projects.length" class="newproj hint">{{ t('app.noProjects') }}</div>
      </div>
      <el-tooltip v-else :content="projectLabel || t('app.noProject')" placement="right">
        <div class="raildot" :class="{ on: !!store.currentId }">{{ (store.currentProject?.key || '·').slice(0, 1) }}</div>
      </el-tooltip>

      <!-- 导航：按「你在流程的哪一步」分组 -->
      <nav class="nav">
        <template v-for="g in navGroups" :key="g.title">
          <div class="navgroup" v-if="!collapsed">
            <span class="gstep">{{ g.step }}</span>{{ g.title }}
          </div>
          <div v-else class="navgroup-rail"></div>
          <el-tooltip v-for="it in g.items" :key="it.path" :content="it.label" placement="right" :disabled="!collapsed">
            <router-link :to="it.path" class="navitem" :class="{ active: isActive(it.path) }">
              <span class="tile" :class="'t-' + it.tint"><el-icon class="ni"><component :is="it.icon" /></el-icon></span>
              <span v-if="!collapsed" class="nl">{{ it.label }}</span>
              <span v-if="!collapsed && it.badge" class="nbadge">{{ it.badge }}</span>
            </router-link>
          </el-tooltip>
        </template>
        <p v-if="!cid && !collapsed" class="navhint">{{ t('app.navHint') }}</p>
      </nav>

      <div class="flowcard" v-if="!collapsed">
        <button class="quick-find-btn" @click="openLlmSettings" style="width: 100%; justify-content: center;">
          <el-icon><Setting /></el-icon>
          <span>全局模型设置</span>
        </button>
      </div>
    </aside>

    <el-dialog v-model="llmSettingsOpen" title="全局 AI 模型设置" width="440px">
      <el-form label-width="90px">
        <el-form-item label="API Base">
          <el-input v-model="llmForm.api_base" placeholder="http://127.0.0.1:3425/v1" />
        </el-form-item>
        <el-form-item label="API Key">
          <el-input v-model="llmForm.api_key" type="password" show-password placeholder="输入全局 API Key" />
        </el-form-item>
        <el-form-item label="模型名称">
          <el-input v-model="llmForm.model" placeholder="gpt-4o-mini / deepseek-chat" />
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
          <button
            v-if="prevNav && route.path !== '/'"
            class="nav-back-chip"
            :title="'按进入顺序回退至：' + prevNav.title"
            @click="onOrderedBack"
          >
            <el-icon><ArrowLeft /></el-icon>
            <span>{{ prevNav.title }}</span>
          </button>
          <span v-if="prevNav && route.path !== '/'" class="crumb-divider">|</span>
          <div class="crumbhome" title="回到工作台首页" @click="$router.push('/')">
            <el-icon><HomeFilled /></el-icon>
          </div>
          <template v-for="(c, idx) in breadcrumbs" :key="idx">
            <span class="crumbsep">/</span>
            <router-link v-if="c.to && !c.current" :to="c.to" class="crumblink">{{ c.label }}</router-link>
            <span v-else class="crumbnow">{{ c.label }}</span>
          </template>
          <span v-if="store.currentProject" class="crumbproj">{{ store.currentProject.key }} · {{ store.currentProject.name }}</span>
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
            :class="{ current: item.path === route.path }"
          >
            <span class="td-dot"></span>
            <span class="td-text">{{ item.title }}</span>
          </router-link>
        </div>
      </div>

      <main class="main" :key="route.fullPath">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>

    <AssistantDrawer v-model="assistantOpen" :project-id="cid" :project-label="currentProjectLabel" />
    <AiMasterDrawer v-model:visible="aiMasterOpen" :project-id="cid || 1" />
    <EntityDrawerHost />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePlatformStore } from './store'
import { api, clearSession } from './api'
import { t, lang, setLang } from './i18n'
import AssistantDrawer from './components/AssistantDrawer.vue'
import AiMasterDrawer from './components/AiMasterDrawer.vue'
import EntityDrawerHost from './components/EntityDrawerHost.vue'
import {
  activePageEntityTitle,
  buildBreadcrumbs,
  commandPaletteOpen,
  getPreviousNavItem,
  navStack,
  smartBack,
} from './navigation'
import { Fold, Expand, HomeFilled, ArrowDown, ArrowLeft, Search, Sunny, Moon, MagicStick, SwitchButton, Monitor, Connection, Tickets, Grid, Coin, Promotion, Lock, TrendCharts, Warning, Share, DataAnalysis, Notebook, Tools, Odometer, DataLine, Aim, User, Document, Setting } from '@element-plus/icons-vue'

const store = usePlatformStore()
const route = useRoute(); const router = useRouter()
const cid = computed(() => store.currentId)
const assistantOpen = ref(false)
const aiMasterOpen = ref(false)
const llmSettingsOpen = ref(false)
const llmForm = ref({ api_base: 'http://127.0.0.1:3425/v1', api_key: '', model: 'gpt-4o-mini' })

async function openLlmSettings() {
  llmSettingsOpen.value = true
  try {
    const r = await fetch('/api/settings/llm/')
    const d = await r.json()
    if (d.config) {
      llmForm.value.api_base = d.config.api_base || llmForm.value.api_base
      llmForm.value.model = d.config.model || llmForm.value.model
    }
  } catch {}
}

async function saveLlmSettings() {
  await fetch('/api/settings/llm/', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(llmForm.value),
  })
  llmSettingsOpen.value = false
}
const collapsed = ref(localStorage.getItem('platform_nav_rail') === '1')
const username = ref(localStorage.getItem('platform_username') || '')
const currentProjectLabel = computed(() => {
  const p = store.projects.find((x: any) => x.id === store.currentId)
  return p ? `${p.key} · ${p.name}` : ''
})
const projectLabel = currentProjectLabel
const currentIdModel = computed({
  get: () => store.currentId,
  set: (v: number) => store.select(v),
})
function toggleCollapse() {
  collapsed.value = !collapsed.value
  localStorage.setItem('platform_nav_rail', collapsed.value ? '1' : '0')
}

const PID = computed(() => store.currentId || 0)
// 导航项 label 全部走 t()：navGroups 是 computed，切换语言后自动重算（无需刷新）
const navGroups = computed(() => [
  {
    step: '1', title: t('nav.group.overview'),
    items: [{ label: t('page.workbench'), icon: Monitor, path: '/', tint: 'indigo' },
            { label: t('page.knowledge'), icon: Notebook, path: `/knowledge/${PID.value}`, tint: 'violet' },
            { label: t('page.environment'), icon: Tools, path: `/environment/${PID.value}`, tint: 'amber' },
      { label: t('page.members'), icon: User, path: `/members/${PID.value}`, tint: 'slate' }],
  },
  {
    step: '2', title: t('nav.group.assets'),
    items: [
      { label: t('page.discovery'), icon: Connection, path: `/discovery/${PID.value}`, tint: 'cyan' },
      { label: t('page.elements'), icon: Grid, path: `/elements/${PID.value}`, tint: 'violet' },
      { label: t('page.testdata'), icon: Coin, path: `/testdata/${PID.value}`, tint: 'amber' },
      { label: t('page.plans'), icon: Tickets, path: `/plans/${PID.value}`, tint: 'sky' },
    ],
  },
  {
    step: '3', title: t('nav.group.execute'),
    items: [
      { label: t('page.pipeline'), icon: Promotion, path: `/pipeline/${PID.value}`, tint: 'indigo' },
      { label: t('page.security'), icon: Lock, path: `/security/${PID.value}`, tint: 'rose' },
      { label: t('page.perf'), icon: TrendCharts, path: `/perf/${PID.value}`, tint: 'amber' },
      { label: t('page.chaos'), icon: Warning, path: `/chaos/${PID.value}`, tint: 'orange' },
    ],
  },
  {
    step: '4', title: t('nav.group.conclusion'),
    items: [
      { label: t('page.matrix'), icon: Share, path: `/matrix/${PID.value}`, tint: 'teal' },
      { label: t('page.report'), icon: DataAnalysis, path: `/report/${PID.value}`, tint: 'green' },
      { label: t('page.capability'), icon: Odometer, path: `/capability/${PID.value}`, tint: 'violet' },
      { label: t('page.effectiveness'), icon: DataLine, path: `/effectiveness/${PID.value}`, tint: 'blue' },
      { label: '度量基准', icon: Aim, path: `/benchmark/${PID.value}`, tint: 'cyan' },
      { label: t('page.iso'), icon: Document, path: `/iso/${PID.value}`, tint: 'slate' },
      { label: t('page.maintenance'), icon: Setting, path: `/maintenance/${PID.value}`, tint: 'amber' },
    ],
  },
])
const flowSteps = computed(() => [t('app.flow.1'), t('app.flow.2'), t('app.flow.3'), t('app.flow.4'), t('app.flow.5')])

// 路径 → i18n key。页面名走 t()，所以顶栏面包屑随语言切换。
const TITLES: Record<string, string> = {
  '/': 'page.workbench', '/discovery': 'page.discovery', '/elements': 'page.elements', '/testdata': 'page.testdata',
  '/plans': 'page.plans', '/pipeline': 'page.pipeline', '/security': 'page.security', '/perf': 'page.perf',
  '/chaos': 'page.chaos', '/matrix': 'page.matrix', '/report': 'page.report',
  '/knowledge': 'page.knowledge', '/environment': 'page.environment', '/capability': 'page.capability',
  '/effectiveness': 'page.effectiveness', '/benchmark': '度量基准', '/members': 'page.members', '/iso': 'page.iso',
  '/maintenance': 'page.maintenance', '/requirement': 'page.requirement', '/testcase': 'page.testcase',
  '/defect': 'page.defect', '/code': 'page.code',
}
const pageName = computed(() => {
  const key = '/' + (route.path.split('/')[1] || '')
  const mapped = TITLES[key] || TITLES[route.path] || 'page.workbench'
  return mapped.startsWith('page.') ? t(mapped) : mapped  // 允许直接写中文（未覆盖 i18n 的新页面）
})

const prevNav = computed(() => getPreviousNavItem())
const recentTrail = computed(() => navStack.value.slice(-6))
const breadcrumbs = computed(() =>
  buildBreadcrumbs(route.path, PID.value, currentProjectLabel.value, activePageEntityTitle.value || pageName.value)
)
function onOrderedBack() {
  smartBack(router, undefined, PID.value)
}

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
function onSwitch(newProjectId?: number) {
  const targetId = newProjectId || store.currentId
  if (!targetId || route.path === '/') return
  const segs = route.path.split('/').filter(Boolean)
  // 若当前在项目级模块页（如 /report/1, /plans/1），切换项目时保留在当前模块并替换为新项目 ID
  const projectScopedHeads = new Set([
    'matrix', 'report', 'discovery', 'elements', 'testdata', 'plans',
    'security', 'perf', 'chaos', 'pipeline', 'knowledge', 'environment',
    'capability', 'effectiveness', 'benchmark', 'members', 'iso', 'maintenance',
  ])
  if (segs.length >= 2 && projectScopedHeads.has(segs[0])) {
    router.push(`/${segs[0]}/${targetId}`)
    return
  }
  // 若当前在单实体详情页（/requirement/:id, /testcase/:id, /defect/:id, /code/:id），切换项目必须回新项目工作台避免作用域错位
  router.push('/')
}
function onUserCommand(cmd: string) { if (cmd === 'logout') logout() }
watch(() => route.path, () => { username.value = localStorage.getItem('platform_username') || '' })
async function logout() {
  try { await api.authLogout() } catch { /* 令牌已失效时直接清理 */ }
  clearSession(); router.push('/login')
}
onMounted(async () => {
  await store.checkHealth()
  try { await store.loadProjects() } catch { /* 后端未连接时保持空列表 */ }
  // 首次进入、项目数 > 0 时给一次轻提示，告诉新手从哪开始
  if (store.projects.length && !sessionStorage.getItem('platform_hint_seen')) {
    sessionStorage.setItem('platform_hint_seen', '1')
  }
})
</script>

<style scoped>
.shell {
  min-height: 100vh; display: flex;
  background: var(--bg);
}

/* ---------------- 侧边栏：精密半透明材质 ---------------- */
.side {
  width: 252px; flex-shrink: 0;
  background:
    radial-gradient(420px 220px at 20% 0%, rgba(56, 189, 248, .10), transparent 70%),
    var(--surface);
  display: flex; flex-direction: column;
  padding: 18px 12px 16px;
  position: sticky; top: 0; height: 100vh; overflow-y: auto;
  border-right: 1px solid var(--line);
  transition: width .3s var(--ease), padding .3s var(--ease), background .2s var(--ease);
  z-index: 30;
}
.side.rail { width: 72px; padding: 18px 12px; }
.brandrow { display: flex; align-items: center; gap: 9px; padding: 0 6px; min-height: 32px; }
.logo {
  width: 28px; height: 28px; border-radius: 8px; flex-shrink: 0;
  background: linear-gradient(135deg, #6d6bff, #a855f7);
  color: #fff; display: grid; place-items: center;
  box-shadow: 0 4px 12px -4px rgba(109, 107, 255, .7), inset 0 1px 0 rgba(255, 255, 255, .35);
}
.brandtext { min-width: 0; flex: 1; }
.brand { font-size: 14.5px; font-weight: 600; letter-spacing: -.015em; line-height: 1.2; white-space: nowrap; }
.brandsub { font-size: 10.5px; color: var(--ink-3); margin-top: 1px; }
.collapse-btn {
  margin-left: auto; width: 24px; height: 24px; border-radius: 6px; border: none; cursor: pointer;
  background: transparent; color: var(--ink-3); display: grid; place-items: center;
  transition: background .15s var(--ease), color .15s var(--ease);
}
.collapse-btn:hover { background: rgba(0, 0, 0, .06); color: var(--ink); }
.side.rail .collapse-btn { margin: 10px auto 0; }

.projectbox { margin: 16px 4px 2px; }
.plabel { font-size: 10.5px; color: var(--ink-3); font-weight: 600; letter-spacing: .01em; margin: 0 4px 6px; }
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
.newproj.hint { cursor: default; text-align: center; font-size: 11.5px; color: var(--ink-3); background: var(--fill-2); }
.raildot {
  margin: 16px auto 4px; width: 34px; height: 34px; border-radius: 9px; display: grid; place-items: center;
  background: #fff; color: var(--ink-3); font-weight: 600;
  box-shadow: 0 0 0 .5px rgba(60,60,67,.14), 0 1px 2px rgba(0,0,0,.04);
}
.raildot.on { color: var(--brand); }

.nav { margin-top: 10px; display: flex; flex-direction: column; gap: 1px; flex: 1; }
.navgroup {
  display: flex; align-items: center; gap: 6px;
  font-size: 11px; color: var(--ink-3); font-weight: 600; letter-spacing: .01em;
  margin: 18px 8px 5px;
}
.gstep {
  min-width: 15px; height: 15px; padding: 0 3px; border-radius: 4px; display: grid; place-items: center;
  background: rgba(120, 120, 128, .14); color: var(--ink-3); font-size: 9.5px; font-weight: 700;
}
.navgroup-rail { height: .5px; background: var(--line); margin: 10px 8px; }
.navitem {
  display: flex; align-items: center; gap: 10px;
  padding: 5px 8px; border-radius: 10px; color: var(--ink-2); min-height: 34px;
  font-size: 13.5px; font-weight: 500; text-decoration: none;
  transition: background .16s var(--ease), color .16s var(--ease), transform .16s var(--ease);
}
.tile {
  width: 26px; height: 26px; border-radius: 8px; flex-shrink: 0;
  display: grid; place-items: center;
  transition: transform .16s var(--ease), box-shadow .16s var(--ease);
}
.navitem .ni { font-size: 14px; transition: color .16s var(--ease); }
.navitem:hover { background: var(--fill-2); color: var(--ink); }
.navitem:hover .tile { transform: scale(1.06); }
.navitem.active {
  background: linear-gradient(90deg, rgba(91, 91, 246, .12), rgba(139, 92, 246, .07));
  color: var(--brand-ink); font-weight: 650;
}
.navitem.active .tile {
  background: linear-gradient(135deg, #6d6bff, #a855f7);
  color: #fff; box-shadow: 0 4px 10px -4px rgba(109, 107, 255, .8);
}
.navitem.active .ni { color: #fff; }

.t-indigo { background: rgba(91, 91, 246, .12); color: #5b5bf6; }
.t-cyan { background: rgba(6, 182, 212, .13); color: #0891b2; }
.t-violet { background: rgba(139, 92, 246, .13); color: #7c3aed; }
.t-amber { background: rgba(245, 158, 11, .15); color: #b45309; }
.t-sky { background: rgba(14, 165, 233, .13); color: #0284c7; }
.t-rose { background: rgba(244, 63, 94, .12); color: #e11d48; }
.t-orange { background: rgba(249, 115, 22, .13); color: #c2410c; }
.t-teal { background: rgba(18, 198, 165, .14); color: #0f766e; }
.t-green { background: rgba(16, 185, 129, .13); color: #047857; }
.navitem.active::before { display: none; }
.navitem .nl { white-space: nowrap; }
.nbadge {
  margin-left: auto; font-size: 10.5px; background: rgba(120,120,128,.12); color: var(--ink-3);
  border-radius: 99px; padding: 1px 7px; font-weight: 600;
}
.side.rail .navitem { justify-content: center; padding: 7px 0; }
.side.rail .navitem .ni { font-size: 17px; }
.navhint { font-size: 12px; color: var(--ink-3); line-height: 1.55; padding: 8px 10px; }

.flowcard {
  margin-top: 14px; padding: 12px; border-radius: 12px;
  background: linear-gradient(160deg, rgba(91, 91, 246, .09), rgba(18, 198, 165, .06));
  border: 1px solid rgba(91, 91, 246, .10);
}
.flowtitle { font-size: 10.5px; font-weight: 600; color: var(--ink-3); letter-spacing: .01em; margin-bottom: 7px; }
.flowstep { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 4px; }
.flowstep li { display: flex; align-items: center; gap: 7px; font-size: 12px; color: var(--ink-2); }
.fnum {
  width: 15px; height: 15px; border-radius: 50%; display: grid; place-items: center;
  background: rgba(120,120,128,.14); color: var(--ink-3); font-size: 9.5px; font-weight: 700;
}
.flowstep li.done .fnum { background: linear-gradient(135deg, #6d6bff, #a855f7); color: #fff; box-shadow: 0 3px 8px -3px rgba(109,107,255,.7); }

/* ---------------- 主区域 ---------------- */
.mainwrap { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.appbar {
  height: 52px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 26px; gap: 16px; position: sticky; top: 0; z-index: 20;
  background: var(--bg-glass, rgba(255, 255, 255, .78));
  backdrop-filter: saturate(180%) blur(24px);
  -webkit-backdrop-filter: saturate(180%) blur(24px);
  border-bottom: 1px solid var(--line);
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
.nav-back-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  height: 26px;
  padding: 0 10px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  white-space: nowrap;
  max-width: 210px;
  overflow: hidden;
  text-overflow: ellipsis;
  transition: all .14s var(--ease);
}
.nav-back-chip:hover {
  border-color: var(--brand);
  color: var(--brand);
  background: var(--brand-soft);
}
.crumb-divider { color: var(--line-strong); margin: 0 2px; }
.quick-find-btn {
  margin-top: 8px;
  width: 100%;
  display: flex;
  align-items: center;
  gap: 6px;
  padding: 6px 10px;
  border-radius: 8px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
  transition: all .15s var(--ease);
}
.quick-find-btn:hover {
  border-color: var(--brand);
  color: var(--ink);
}
.quick-find-btn kbd, .cmd-trigger kbd {
  margin-left: auto;
  font-size: 10.5px;
  padding: 1px 5px;
  border-radius: 4px;
  background: var(--fill);
  color: var(--ink-3);
  font-family: var(--el-font-family);
}
.cmd-trigger, .theme-btn {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 99px;
  border: 1px solid var(--line);
  background: var(--surface-2);
  color: var(--ink-2);
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: all .15s var(--ease);
}
.cmd-trigger:hover, .theme-btn:hover {
  border-color: var(--brand);
  color: var(--ink);
}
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
.lp-cyan .el-icon { color: #38bdf8; }
.lp-violet .el-icon { color: #a855f7; }
.lp-teal .el-icon { color: #14b8a6; }
.lp-emerald .el-icon { color: #10b981; }

/* 顶栏 3D 最近访问轨迹条 */
.trail-dock-3d {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 26px;
  background: var(--surface-2);
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  overflow-x: auto;
}
.td-label {
  font-size: 10.5px;
  font-weight: 700;
  text-transform: uppercase;
  letter-spacing: .06em;
  color: var(--ink-3);
  padding: 2px 6px;
  border-radius: 4px;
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
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 3px 10px;
  border-radius: 7px;
  background: var(--surface);
  border: 1px solid var(--line);
  color: var(--ink-2);
  font-size: 12px;
  white-space: nowrap;
  box-shadow: 0 2px 0 -1px rgba(0, 0, 0, .2);
  transition: all .14s var(--ease);
}
.td-pill:hover {
  border-color: var(--brand);
  color: var(--ink);
  transform: translateY(-1px);
  opacity: 1;
}
.td-pill.current {
  border-color: var(--brand);
  background: var(--brand-soft);
  color: var(--brand);
  font-weight: 600;
}
.td-dot {
  width: 5px;
  height: 5px;
  border-radius: 50%;
  background: var(--ink-4);
}
.td-pill.current .td-dot {
  background: var(--brand);
  box-shadow: 0 0 6px var(--brand);
}
.td-text {
  max-width: 180px;
  overflow: hidden;
  text-overflow: ellipsis;
}
.crumbproj { color: var(--ink-3); font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.crumbproj::before { content: '·'; margin-right: 6px; color: var(--ink-4); }
.appbar .right { display: flex; align-items: center; gap: 10px; }
.health {
  display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3);
  padding: 4px 9px; border-radius: 99px; background: rgba(120,120,128,.10); cursor: default;
}
.health .dot { width: 6px; height: 6px; border-radius: 50%; background: var(--danger); }
.health.ok { color: var(--ok-ink); background: var(--ok-soft); }
.health.ok .dot { background: var(--ok); animation: pulseDot 2.6s ease infinite; }
.htext { font-weight: 500; }
/* 语言切换：中 / EN，点击即时切换，不刷新页面 */
.langsw {
  display: flex; align-items: center; gap: 2px; height: 28px; padding: 0 6px;
  border-radius: 99px; background: rgba(120,120,128,.10); font-size: 11.5px;
}
.langbtn {
  border: none; background: transparent; cursor: pointer; padding: 2px 5px; border-radius: 6px;
  color: var(--ink-3); font-size: 11.5px; font-weight: 600; font-family: inherit;
  transition: background .15s var(--ease), color .15s var(--ease);
}
.langbtn:hover { background: rgba(0,0,0,.05); color: var(--ink); }
.langbtn.on { background: #fff; color: var(--brand-ink); box-shadow: 0 0 0 .5px rgba(60,60,67,.14); }
.langsep { color: var(--ink-4); font-size: 10.5px; }
.ai-btn {
  display: flex; align-items: center; gap: 5px; height: 28px; padding: 0 12px;
  border-radius: 99px; border: none; cursor: pointer; font-size: 12.5px; font-weight: 590;
  color: #fff; background: linear-gradient(135deg, #a855f7, #7c3aed);
  box-shadow: 0 4px 12px -4px rgba(168, 85, 247, .75);
  transition: filter .16s var(--ease), transform .12s var(--ease);
}
.ai-btn:hover { filter: brightness(1.06); }
.ai-btn:active { transform: scale(.96); }
.userbtn {
  display: flex; align-items: center; gap: 7px; height: 30px; padding: 0 7px 0 3px;
  border-radius: 99px; border: none; background: transparent; cursor: pointer;
  transition: background .15s var(--ease);
}
.userbtn:hover { background: rgba(0,0,0,.05); }
.avatar {
  width: 26px; height: 26px; border-radius: 50%; display: grid; place-items: center;
  background: linear-gradient(135deg, #6d6bff, #12c6a5); color: #fff;
  font-size: 12px; font-weight: 600;
  box-shadow: inset 0 .5px 0 rgba(255,255,255,.4);
}
.uname { font-size: 13px; font-weight: 500; color: var(--ink); }
.chev { font-size: 10px; color: var(--ink-4); }
.ddrole { font-size: 12px; color: var(--ink-3); }

.main {
  flex: 1; padding: 28px 36px 64px; min-width: 0;
  position: relative;
}
.main > * { width: 100%; }
@media (max-width: 1100px) {
  .side { width: 72px; padding: 18px 12px; }
  .side .brandtext, .side .projectbox, .side .navgroup span, .side .flowcard, .side .navitem .nl { display: none; }
  .side .navitem { justify-content: center; }
  .appbar { padding: 0 16px; }
  .main { padding: 20px 16px 48px; }
}
/* 窄屏：顶栏只保留图标，避免 450px 的右侧工具条把页面撑出横向滚动 */
@media (max-width: 700px) {
  .appbar { padding: 0 10px; gap: 8px; }
  .appbar .right { gap: 6px; }
  .cmd-trigger span, .cmd-trigger kbd, .theme-btn span, .health .htext,
  .uname, .ai-btn span, .crumbproj { display: none; }
  .cmd-trigger, .ai-btn { padding: 0 8px; }
  .langsw { padding: 0 4px; }
  .theme-btn { padding: 0 6px; }
  .pactions { flex-wrap: wrap; }
}
</style>
