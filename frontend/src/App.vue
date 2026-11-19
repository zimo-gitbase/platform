<template>
  <router-view v-if="route.path === '/login'" />
  <div class="shell" v-else>
    <!-- ================= 侧边栏 ================= -->
    <aside class="side" :class="{ rail: collapsed }">
      <div class="brandrow">
        <div class="logo"><el-icon :size="19"><CircleCheckFilled /></el-icon></div>
        <div v-if="!collapsed" class="brandtext">
          <div class="brand">智能测试平台</div>
          <div class="brandsub">全流程质量闭环</div>
        </div>
        <button class="collapse-btn" :title="collapsed ? '展开导航' : '收起导航'" @click="toggleCollapse">
          <el-icon><component :is="collapsed ? Expand : Fold" /></el-icon>
        </button>
      </div>

      <!-- 项目切换：这是全局作用域，必须一眼看到 -->
      <div class="projectbox" v-if="!collapsed">
        <div class="plabel">当前项目</div>
        <el-select v-model="currentIdModel" placeholder="选择项目" class="pswitch" @change="onSwitch"
                   :disabled="!store.projects.length">
          <el-option v-for="p in store.projects" :key="p.id" :label="p.key + ' · ' + p.name" :value="p.id">
            <div class="optrow"><span class="optkey">{{ p.key }}</span><span>{{ p.name }}</span></div>
          </el-option>
        </el-select>
        <button v-if="!store.projects.length" class="newproj" @click="$router.push('/')">先去工作台建一个项目</button>
      </div>
      <el-tooltip v-else :content="projectLabel || '未选择项目'" placement="right">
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
              <el-icon class="ni"><component :is="it.icon" /></el-icon>
              <span v-if="!collapsed" class="nl">{{ it.label }}</span>
              <span v-if="!collapsed && it.badge" class="nbadge">{{ it.badge }}</span>
            </router-link>
          </el-tooltip>
        </template>
        <p v-if="!cid && !collapsed" class="navhint">选择项目后，全部功能导航会亮起。</p>
      </nav>

      <!-- 主流程：给新手一条可照抄的路径 -->
      <div class="flowcard" v-if="!collapsed">
        <div class="flowtitle">主流程</div>
        <ol class="flowstep">
          <li v-for="(s, i) in flowSteps" :key="s" :class="{ done: i === 0 }">
            <span class="fnum">{{ i + 1 }}</span>{{ s }}
          </li>
        </ol>
      </div>
    </aside>

    <!-- ================= 主区域 ================= -->
    <div class="mainwrap">
      <header class="appbar">
        <div class="left">
          <div class="crumbhome" @click="$router.push('/')">
            <el-icon><HomeFilled /></el-icon>
          </div>
          <span class="crumbsep">/</span>
          <span class="crumbnow">{{ pageName }}</span>
          <span v-if="store.currentProject" class="crumbproj">{{ store.currentProject.key }} · {{ store.currentProject.name }}</span>
        </div>
        <div class="right">
          <div class="health" :class="{ ok: store.healthOk }" :title="store.healthOk ? '后端服务正常' : '后端未连接，请先运行 sh start-dev.sh'">
            <span class="dot"></span>
            <span class="htext">{{ store.healthOk ? '服务正常' : '未连接' }}</span>
          </div>
          <button class="ai-btn" @click="assistantOpen = true">
            <el-icon><MagicStick /></el-icon>
            <span>AI 助手</span>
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
                  <span class="ddrole">Owner · 单人全权</span>
                </el-dropdown-item>
                <el-dropdown-item divided command="logout">
                  <el-icon><SwitchButton /></el-icon> 退出登录
                </el-dropdown-item>
              </el-dropdown-menu>
            </template>
          </el-dropdown>
        </div>
      </header>

      <main class="main" :key="route.fullPath">
        <router-view v-slot="{ Component }">
          <transition name="page" mode="out-in">
            <component :is="Component" />
          </transition>
        </router-view>
      </main>
    </div>

    <AssistantDrawer v-model="assistantOpen" :project-id="cid" :project-label="currentProjectLabel" />
  </div>
</template>

<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { usePlatformStore } from './store'
import { api, clearSession } from './api'
import AssistantDrawer from './components/AssistantDrawer.vue'
import { Fold, Expand, HomeFilled, ArrowDown, MagicStick, SwitchButton, Monitor, Connection, Tickets, Grid, Coin, Promotion, Lock, TrendCharts, Warning, Share, DataAnalysis } from '@element-plus/icons-vue'

const store = usePlatformStore()
const route = useRoute(); const router = useRouter()
const cid = computed(() => store.currentId)
const assistantOpen = ref(false)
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
const navGroups = computed(() => [
  {
    step: '1', title: '概览',
    items: [{ label: '工作台', icon: Monitor, path: '/' }],
  },
  {
    step: '2', title: '准备资产',
    items: [
      { label: '接口发现', icon: Connection, path: `/discovery/${PID.value}` },
      { label: '元素库', icon: Grid, path: `/elements/${PID.value}` },
      { label: '数据工厂', icon: Coin, path: `/testdata/${PID.value}` },
      { label: '测试计划', icon: Tickets, path: `/plans/${PID.value}` },
    ],
  },
  {
    step: '3', title: '执行与验证',
    items: [
      { label: '全流程测试', icon: Promotion, path: `/pipeline/${PID.value}` },
      { label: '安全扫描', icon: Lock, path: `/security/${PID.value}` },
      { label: '性能检查', icon: TrendCharts, path: `/perf/${PID.value}` },
      { label: '故障演练', icon: Warning, path: `/chaos/${PID.value}` },
    ],
  },
  {
    step: '4', title: '质量结论',
    items: [
      { label: '追溯矩阵', icon: Share, path: `/matrix/${PID.value}` },
      { label: '测试报告', icon: DataAnalysis, path: `/report/${PID.value}` },
    ],
  },
])
const flowSteps = ['导入需求', '生成用例', '生成代码', '执行与回归', '看报告定结论']

const TITLES: Record<string, string> = {
  '/': '工作台', '/discovery': '接口发现', '/elements': '元素库', '/testdata': '数据工厂',
  '/plans': '测试计划', '/pipeline': '全流程测试', '/security': '安全扫描', '/perf': '性能检查',
  '/chaos': '故障演练', '/matrix': '追溯矩阵', '/report': '测试报告',
  '/requirement': '需求详情', '/testcase': '用例详情', '/defect': '缺陷详情', '/code': '代码编辑器',
}
const pageName = computed(() => {
  const key = '/' + (route.path.split('/')[1] || '')
  return TITLES[key] || TITLES[route.path] || '工作台'
})
function isActive(path: string) {
  if (path === '/') return route.path === '/'
  const head = '/' + (route.path.split('/')[1] || '')
  return head === '/' + (path.split('/')[1] || '')
}
function onSwitch() { if (route.path !== '/' && !route.path.startsWith('/requirement') && !route.path.startsWith('/testcase') && !route.path.startsWith('/defect') && !route.path.startsWith('/code')) router.push('/') }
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
  background:
    radial-gradient(1200px 500px at 12% -10%, rgba(26,115,232,.06), transparent 60%),
    var(--bg);
}

/* ---------------- 侧边栏 ---------------- */
.side {
  width: 236px; flex-shrink: 0; background: var(--surface);
  display: flex; flex-direction: column;
  padding: 16px 12px 14px;
  position: sticky; top: 0; height: 100vh; overflow-y: auto;
  box-shadow: 1px 0 0 var(--line-soft), 8px 0 24px -24px rgba(16,24,40,.35);
  transition: width .28s var(--ease), padding .28s var(--ease);
  z-index: 30;
}
.side.rail { width: 66px; padding: 16px 9px; }
.brandrow { display: flex; align-items: center; gap: 10px; padding: 2px 4px 0; min-height: 36px; }
.logo {
  width: 34px; height: 34px; border-radius: 10px; flex-shrink: 0;
  background: linear-gradient(160deg, #4a96f4, var(--brand) 55%, #1558c0);
  color: #fff; display: grid; place-items: center;
  box-shadow: 0 2px 4px rgba(26,115,232,.3), inset 0 1px 0 rgba(255,255,255,.35);
}
.brandtext { min-width: 0; flex: 1; }
.brand { font-size: 15px; font-weight: 650; letter-spacing: -.01em; line-height: 1.25; white-space: nowrap; }
.brandsub { font-size: 11px; color: var(--ink-3); letter-spacing: .02em; }
.collapse-btn {
  margin-left: auto; width: 26px; height: 26px; border-radius: 7px; border: none; cursor: pointer;
  background: transparent; color: var(--ink-3); display: grid; place-items: center;
  transition: all .18s var(--ease);
}
.collapse-btn:hover { background: var(--surface-2); color: var(--ink); }
.side.rail .collapse-btn { margin: 8px auto 0; }

.projectbox { margin: 18px 2px 4px; }
.plabel { font-size: 11px; color: var(--ink-3); letter-spacing: .04em; font-weight: 600; margin: 0 2px 6px; }
.pswitch { width: 100%; }
.pswitch :deep(.el-select__wrapper) { box-shadow: 0 0 0 1px var(--line) inset !important; background: var(--surface-2) !important; }
.optrow { display: flex; align-items: center; gap: 8px; }
.optkey { font-size: 11px; font-weight: 700; color: var(--brand-ink); background: var(--brand-soft); padding: 0 6px; border-radius: 4px; }
.newproj {
  margin-top: 8px; width: 100%; border: 1px dashed #d6dbe4; background: transparent; color: var(--brand-ink);
  border-radius: 9px; padding: 8px; font-size: 12.5px; cursor: pointer; transition: all .18s var(--ease);
}
.newproj:hover { background: var(--brand-soft); border-color: #bcd3f8; }
.raildot {
  margin: 14px auto 4px; width: 34px; height: 34px; border-radius: 10px; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-4); font-weight: 700; cursor: default;
}
.raildot.on { background: var(--brand-soft); color: var(--brand-ink); }

.nav { margin-top: 14px; display: flex; flex-direction: column; gap: 2px; flex: 1; }
.navgroup {
  display: flex; align-items: center; gap: 6px;
  font-size: 11px; color: var(--ink-3); font-weight: 600; letter-spacing: .03em;
  margin: 14px 8px 6px;
}
.gstep {
  width: 16px; height: 16px; border-radius: 5px; display: grid; place-items: center;
  background: var(--surface-2); color: var(--ink-3); font-size: 10px; font-weight: 700;
}
.navgroup-rail { height: 1px; background: var(--line-soft); margin: 10px 8px; }
.navitem {
  position: relative; display: flex; align-items: center; gap: 10px;
  padding: 9px 10px; border-radius: 9px; color: var(--ink-2);
  font-size: 13.5px; font-weight: 550; text-decoration: none;
  transition: background .16s var(--ease), color .16s var(--ease), transform .16s var(--ease);
}
.navitem .ni { font-size: 16px; color: var(--ink-3); transition: color .16s var(--ease); }
.navitem:hover { background: var(--surface-2); color: var(--ink); transform: translateX(1px); }
.navitem:hover .ni { color: var(--ink-2); }
.navitem.active { background: var(--brand-soft); color: var(--brand-ink); font-weight: 600; }
.navitem.active .ni { color: var(--brand); }
.navitem.active::before {
  content: ''; position: absolute; left: -12px; top: 50%; transform: translateY(-50%);
  width: 3px; height: 18px; border-radius: 0 3px 3px 0; background: var(--brand);
  animation: fadeIn .2s var(--ease);
}
.navitem .nl { white-space: nowrap; }
.nbadge {
  margin-left: auto; font-size: 10.5px; background: var(--line-soft); color: var(--ink-3);
  border-radius: 99px; padding: 1px 7px; font-weight: 600;
}
.side.rail .navitem { justify-content: center; padding: 10px 0; }
.side.rail .navitem .ni { font-size: 18px; }
.navhint { font-size: 12px; color: var(--ink-3); line-height: 1.65; padding: 8px 10px; }

.flowcard {
  margin-top: 16px; padding: 12px 12px 10px; border-radius: 12px;
  background: linear-gradient(180deg, #f7f9fc, var(--surface-2));
  box-shadow: inset 0 1px 0 #fff, var(--shadow-xs);
}
.flowtitle { font-size: 11px; font-weight: 600; color: var(--ink-3); letter-spacing: .04em; margin-bottom: 6px; }
.flowstep { list-style: none; margin: 0; padding: 0; display: flex; flex-direction: column; gap: 3px; }
.flowstep li { display: flex; align-items: center; gap: 7px; font-size: 12px; color: var(--ink-2); padding: 2px 0; }
.fnum {
  width: 15px; height: 15px; border-radius: 50%; display: grid; place-items: center;
  background: #fff; color: var(--ink-3); font-size: 9.5px; font-weight: 700;
  box-shadow: inset 0 0 0 1px var(--line);
}
.flowstep li.done .fnum { background: var(--brand); color: #fff; box-shadow: none; }

/* ---------------- 主区域 ---------------- */
.mainwrap { flex: 1; min-width: 0; display: flex; flex-direction: column; }
.appbar {
  height: 56px; display: flex; align-items: center; justify-content: space-between;
  padding: 0 28px; gap: 16px; position: sticky; top: 0; z-index: 20;
  background: rgba(255,255,255,.82); backdrop-filter: saturate(180%) blur(12px);
  box-shadow: 0 1px 0 rgba(16,24,40,.06);
}
.appbar .left { display: flex; align-items: center; gap: 8px; min-width: 0; font-size: 13px; }
.crumbhome {
  width: 28px; height: 28px; border-radius: 8px; display: grid; place-items: center;
  color: var(--ink-3); cursor: pointer; transition: all .18s var(--ease);
}
.crumbhome:hover { background: var(--surface-2); color: var(--brand); }
.crumbsep { color: #ccd2db; }
.crumbnow { font-weight: 600; color: var(--ink); white-space: nowrap; }
.crumbproj { color: var(--ink-3); font-size: 12.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.crumbproj::before { content: '·'; margin-right: 6px; color: #ccd2db; }
.appbar .right { display: flex; align-items: center; gap: 10px; }
.health {
  display: flex; align-items: center; gap: 6px; font-size: 12px; color: var(--ink-3);
  padding: 5px 10px; border-radius: 99px; background: var(--surface-2); cursor: default;
  transition: background .2s var(--ease);
}
.health .dot { width: 7px; height: 7px; border-radius: 50%; background: var(--danger); }
.health.ok { color: #14682f; background: var(--ok-soft); }
.health.ok .dot { background: var(--ok); animation: pulseDot 2.4s ease infinite; }
.htext { font-weight: 550; }
.ai-btn {
  display: flex; align-items: center; gap: 6px; height: 32px; padding: 0 14px;
  border-radius: 99px; border: none; cursor: pointer; font-size: 13px; font-weight: 600;
  color: #fff; background: linear-gradient(160deg, #8a6bf5, var(--ai));
  box-shadow: 0 2px 4px rgba(113,80,232,.25), 0 8px 18px -10px rgba(113,80,232,.7);
  transition: transform .16s var(--ease), box-shadow .2s var(--ease);
}
.ai-btn:hover { transform: translateY(-1px); box-shadow: 0 3px 6px rgba(113,80,232,.28), 0 12px 22px -10px rgba(113,80,232,.75); }
.ai-btn:active { transform: translateY(0); }
.userbtn {
  display: flex; align-items: center; gap: 8px; height: 34px; padding: 0 8px 0 4px;
  border-radius: 99px; border: none; background: transparent; cursor: pointer;
  transition: background .18s var(--ease);
}
.userbtn:hover { background: var(--surface-2); }
.avatar {
  width: 28px; height: 28px; border-radius: 50%; display: grid; place-items: center;
  background: linear-gradient(160deg, #6aa4f2, var(--brand)); color: #fff;
  font-size: 12.5px; font-weight: 700; box-shadow: inset 0 1px 0 rgba(255,255,255,.4);
}
.uname { font-size: 13px; font-weight: 550; color: var(--ink-2); }
.chev { font-size: 11px; color: var(--ink-4); }
.ddrole { font-size: 12px; color: var(--ink-3); }

.main {
  flex: 1; padding: 26px 28px 48px; min-width: 0;
  position: relative;
}
@media (max-width: 1100px) {
  .side { width: 66px; padding: 16px 9px; }
  .side .brandtext, .side .projectbox, .side .navgroup span, .side .flowcard, .side .navitem .nl { display: none; }
  .side .navitem { justify-content: center; }
  .appbar { padding: 0 18px; }
  .main { padding: 20px 18px 40px; }
}
</style>
