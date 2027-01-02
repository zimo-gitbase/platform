import { reactive, ref } from 'vue'
import type { RouteLocationNormalizedLoaded, Router } from 'vue-router'
import { t } from './i18n'

export interface NavStackItem {
  key: string
  fullPath: string
  path: string
  title: string
  scrollY: number
  timestamp: number
  projectId?: number
}

export interface CrumbItem {
  label: string
  to?: string
  current?: boolean
}

export type EntityKind = 'requirement' | 'testcase' | 'defect' | 'code'

export interface DrawerEntity {
  type: EntityKind
  id?: number
  code?: string
  title?: string
  projectId?: number
}

const STORAGE_KEY = 'platform_nav_stack_v1'
const MAX_STACK = 20

const FOOTPRINT_STORAGE_KEY = 'platform_footprint_tabs_v1'
export const MAX_FOOTPRINTS = 10

function loadInitialStack(): NavStackItem[] {
  try {
    const raw = sessionStorage.getItem(STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    return Array.isArray(parsed) ? parsed : []
  } catch {
    return []
  }
}

/** 足迹去重键：测试管理子页签（requirements/testcases/defects）归并到同一「测试管理」足迹，避免出现重复同名标签 */
export function canonicalFootprintKey(path: string): string {
  const m = path.match(/^\/test-mgmt\/([^/]+)(?:\/.*)?$/)
  if (m) return `/test-mgmt/${m[1]}`
  return path
}

function loadInitialFootprints(): NavStackItem[] {
  try {
    const raw = sessionStorage.getItem(FOOTPRINT_STORAGE_KEY)
    const parsed = raw ? JSON.parse(raw) : []
    if (!Array.isArray(parsed)) return []
    const seen = new Set<string>()
    const deduped: NavStackItem[] = []
    for (const x of parsed) {
      if (!x || typeof x.path !== 'string') continue
      const key = canonicalFootprintKey(x.path)
      if (seen.has(key)) continue
      seen.add(key)
      deduped.push({ ...x, key })
    }
    return deduped.slice(-MAX_FOOTPRINTS)
  } catch {
    return []
  }
}

export const navStack = ref<NavStackItem[]>(loadInitialStack())
export const footprintTabs = ref<NavStackItem[]>(loadInitialFootprints())
export const activePageEntityTitle = ref<string>('')

function persistStack() {
  try {
    sessionStorage.setItem(STORAGE_KEY, JSON.stringify(navStack.value))
  } catch {
    // ignore storage quota errors
  }
}

function persistFootprints() {
  try {
    sessionStorage.setItem(FOOTPRINT_STORAGE_KEY, JSON.stringify(footprintTabs.value))
  } catch {
    // ignore storage quota errors
  }
}

/** 维护独立足迹队列：按打开顺序从左往右排列，最多保留 10 个，第 11 个加入时自动移除第 1 个。 */
const entityHeads = new Set(['requirement','testcase','defect','code'])
function routeScope(to: RouteLocationNormalizedLoaded): number | undefined {
  const direct=Number(to.params.projectId)
  if(direct>0)return direct
  if(entityHeads.has(to.path.split('/')[1])){
    const current=Number(localStorage.getItem('platform_current_project')||0)
    return current>0?current:undefined
  }
  return undefined
}

function recordFootprint(to: RouteLocationNormalizedLoaded) {
  if (to.path === '/login' || to.path === '/onboarding') return
  const key = canonicalFootprintKey(to.path)
  const existingIdx = footprintTabs.value.findIndex((item) => item.key === key)
  if (existingIdx !== -1) {
    const target = footprintTabs.value[existingIdx]
    target.fullPath = to.fullPath
    target.path = to.path
    target.timestamp = Date.now()
    target.projectId=routeScope(to)
    persistFootprints()
    return
  }
  const next: NavStackItem[] = [
    ...footprintTabs.value,
    {
      key,
      fullPath: to.fullPath,
      path: to.path,
      projectId:routeScope(to),
      title: getRouteReadableTitle(to.path),
      scrollY: 0,
      timestamp: Date.now(),
    },
  ]
  if (next.length > MAX_FOOTPRINTS) {
    next.splice(0, next.length - MAX_FOOTPRINTS)
  }
  footprintTabs.value = next
  persistFootprints()
}

/** 路由元数据映射：定义每个模块的所属工作域、标题与父级路径 */
export const ROUTE_META: Record<
  string,
  { groupKey: string; titleKey: string; parentPath?: (pid: number) => string; isRootDomain?: boolean }
> = {
  '/': { groupKey: 'nav.group.overview', titleKey: 'page.workbench', isRootDomain: true },
  '/knowledge': { groupKey: 'nav.group.assets', titleKey: 'page.knowledge', isRootDomain: true },
  '/environment': { groupKey: 'nav.group.governance', titleKey: 'page.environment', isRootDomain: true },
  '/members': { groupKey: 'nav.group.governance', titleKey: 'page.members', isRootDomain: true },
  '/discovery': { groupKey: 'nav.group.assets', titleKey: 'page.discovery', isRootDomain: true },
  '/test-mgmt': { groupKey: 'nav.group.assets', titleKey: 'page.testmgmt', isRootDomain: true },
  '/elements': { groupKey: 'nav.group.assets', titleKey: 'page.elements', isRootDomain: true },
  '/testdata': { groupKey: 'nav.group.assets', titleKey: 'page.testdata', isRootDomain: true },
  '/plans': { groupKey: 'nav.group.execute', titleKey: 'page.plans', isRootDomain: true },
  '/pipeline': { groupKey: 'nav.group.execute', titleKey: 'page.pipeline', isRootDomain: true },
  '/security': { groupKey: 'nav.group.execute', titleKey: 'page.security', isRootDomain: true },
  '/perf': { groupKey: 'nav.group.execute', titleKey: 'page.perf', isRootDomain: true },
  '/chaos': { groupKey: 'nav.group.execute', titleKey: 'page.chaos', isRootDomain: true },
  '/matrix': { groupKey: 'nav.group.conclusion', titleKey: 'page.matrix', isRootDomain: true },
  '/report': { groupKey: 'nav.group.conclusion', titleKey: 'page.report', isRootDomain: true },
  '/capability': { groupKey: 'nav.group.conclusion', titleKey: 'page.capability', isRootDomain: true },
  '/effectiveness': {
    groupKey: 'nav.group.conclusion',
    titleKey: 'page.effectiveness',
  },
  '/benchmark': {
    groupKey: 'nav.group.conclusion',
    titleKey: 'page.benchmark',
  },
  '/iso': { groupKey: 'nav.group.governance', titleKey: 'page.iso', isRootDomain: true },
  '/maintenance': { groupKey: 'nav.group.governance', titleKey: 'page.maintenance', isRootDomain: true },
  '/requirement': {
    groupKey: 'nav.group.assets',
    titleKey: 'page.requirement',
    parentPath: (pid) => (pid ? `/test-mgmt/${pid}` : '/'),
  },
  '/testcase': {
    groupKey: 'nav.group.assets',
    titleKey: 'page.testcase',
    parentPath: (pid) => (pid ? `/test-mgmt/${pid}` : '/'),
  },
  '/defect': {
    groupKey: 'nav.group.assets',
    titleKey: 'page.defect',
    parentPath: (pid) => (pid ? `/test-mgmt/${pid}` : '/'),
  },
  '/code': {
    groupKey: 'nav.group.assets',
    titleKey: 'page.code',
    parentPath: (pid) => (pid ? `/test-mgmt/${pid}` : '/'),
  },
}

export function resolveLabel(keyOrText: string): string {
  if (!keyOrText) return ''
  if (keyOrText.includes('.')) {
    const translated = t(keyOrText)
    return translated !== keyOrText ? translated : keyOrText
  }
  return keyOrText
}

export function routeHead(path: string): string {
  return '/' + (path.split('/')[1] || '')
}

export function getRouteReadableTitle(path: string, customEntityTitle?: string): string {
  const head = routeHead(path)
  const meta = ROUTE_META[head] || ROUTE_META['/']
  const base = resolveLabel(meta.titleKey)
  if (customEntityTitle && ['/requirement', '/testcase', '/defect', '/code'].includes(head)) {
    return `${base} · ${customEntityTitle}`
  }
  const seg2 = path.split('/')[2]
  if (seg2 && ['/requirement', '/testcase', '/defect', '/code'].includes(head)) {
    return `${base} #${seg2}`
  }
  return base
}

/** 记录路由跳转栈（带防环截断与滚动条位置保存）+ 独立足迹标签队列 */
export function recordRouteTransition(to: RouteLocationNormalizedLoaded, from?: RouteLocationNormalizedLoaded) {
  if (to.path === '/login') return

  recordFootprint(to)

  // 更新上一条栈顶的滚动位置
  if (from && from.path && from.path !== '/login' && navStack.value.length > 0) {
    const top = navStack.value[navStack.value.length - 1]
    if (top.path === from.path) {
      top.scrollY = window.scrollY || 0
      top.fullPath = from.fullPath
      if (activePageEntityTitle.value) {
        top.title = getRouteReadableTitle(from.path, activePageEntityTitle.value)
      }
    }
  }

  activePageEntityTitle.value = ''
  const key = to.path
  const existingIdx = navStack.value.findIndex((item) => item.key === key)

  // 防环机制：如果目标页面已在栈中，直接截断到该位置，不产生无限 A->B->A->B 循环
  if (existingIdx !== -1) {
    const target = navStack.value[existingIdx]
    target.fullPath = to.fullPath
    target.timestamp = Date.now()
    target.projectId=routeScope(to)
    navStack.value = navStack.value.slice(0, existingIdx + 1)
    persistStack()
    if (target.scrollY > 0) {
      setTimeout(() => window.scrollTo({ top: target.scrollY, behavior: 'instant' as ScrollBehavior }), 60)
    }
    return
  }

  // 如果是从侧栏直接切换到工作台首页，重置钻取栈
  if (to.path === '/') {
    navStack.value = [
      {
        key: '/',
        fullPath: to.fullPath,
        path: '/',
        title: getRouteReadableTitle('/'),
        scrollY: 0,
        timestamp: Date.now(),
      },
    ]
    persistStack()
    return
  }

  navStack.value.push({
    key,
    fullPath: to.fullPath,
    path: to.path,
    projectId:routeScope(to),
    title: getRouteReadableTitle(to.path),
    scrollY: 0,
    timestamp: Date.now(),
  })
  if (navStack.value.length > MAX_STACK) {
    navStack.value.shift()
  }
  persistStack()
}

export function setCurrentEntityTitle(title: string) {
  activePageEntityTitle.value = title
  let activePath = ''
  if (navStack.value.length > 0) {
    const top = navStack.value[navStack.value.length - 1]
    top.title = title
    activePath = top.path
    persistStack()
  }
  if (activePath) {
    const fp = footprintTabs.value.find((item) => item.path === activePath)
    if (fp) {
      fp.title = title
      persistFootprints()
    }
  }
}

/** 获取上一个可回退节点 */
export function getPreviousNavItem(): NavStackItem | null {
  if (navStack.value.length < 2) return null
  return navStack.value[navStack.value.length - 2]
}

/** 有序智能回退：优先走导航栈并恢复来源上下文，栈空时走层级父路径或 fallback */
export function smartBack(router: Router, fallbackPath?: string, projectId?: number) {
  const prev = getPreviousNavItem()
  if (prev) {
    navStack.value.pop()
    persistStack()
    router.push(prev.fullPath).then(() => {
      if (prev.scrollY > 0) {
        setTimeout(() => window.scrollTo({ top: prev.scrollY, behavior: 'smooth' }), 80)
      }
    })
    return
  }
  const currentPath = router.currentRoute.value.path
  const head = routeHead(currentPath)
  const meta = ROUTE_META[head]
  if (meta?.parentPath && projectId) {
    router.push(meta.parentPath(projectId))
    return
  }
  if (fallbackPath && fallbackPath !== currentPath) {
    router.push(fallbackPath)
    return
  }
  router.push('/')
}

/** 生成 3~4 级静态层级面包屑 */
const TEST_MGMT_TABS: Record<string, string> = {
  requirements: 'testmgmt.tabRequirements',
  testcases: 'testmgmt.tabTestcases',
  defects: 'testmgmt.tabDefects',
}

/** 每个工作域的默认落地页，用于面包屑中的分组链接 */
function groupLanding(groupKey: string, projectId: number): string {
  if (!projectId) return '/'
  const routes: Record<string, string> = {
    'nav.group.assets': `/test-mgmt/${projectId}`,
    'nav.group.execute': `/plans/${projectId}`,
    'nav.group.conclusion': `/report/${projectId}`,
    'nav.group.governance': `/environment/${projectId}`,
  }
  return routes[groupKey] || '/'
}

export function buildBreadcrumbs(
  path: string,
  projectId: number,
  _projectLabel: string,
  entityTitle?: string
): CrumbItem[] {
  const head = routeHead(path)
  const meta = ROUTE_META[head] || ROUTE_META['/']

  if (head === '/') {
    return [{ label: resolveLabel('page.workbench'), current: true }]
  }

  const crumbs: CrumbItem[] = []

  // 一级工作域（测试资产 / 测试执行 / 质量度量 / 项目治理）
  const domainLabel = resolveLabel(meta.groupKey)
  if (domainLabel) {
    crumbs.push({
      label: domainLabel,
      to: groupLanding(meta.groupKey, projectId),
    })
  }

  // 父级模块（如实体详情归属于测试管理）
  if (meta.parentPath && projectId) {
    const parentUrl = meta.parentPath(projectId)
    const parentHead = routeHead(parentUrl)
    const parentMeta = ROUTE_META[parentHead]
    if (parentMeta) {
      crumbs.push({
        label: resolveLabel(parentMeta.titleKey),
        to: parentUrl,
      })
    }
  }

  // 测试管理是「入口 + 三个子页面」，面包屑展开到当前子页面
  if (head === '/test-mgmt') {
    const tabKey = TEST_MGMT_TABS[path.split('/')[3]]
    if (tabKey) {
      crumbs.push({
        label: resolveLabel(meta.titleKey),
        to: projectId ? `/test-mgmt/${projectId}` : '/',
      })
      crumbs.push({ label: resolveLabel(tabKey), current: true })
      return crumbs
    }
  }

  // 当前页
  crumbs.push({
    label: entityTitle || resolveLabel(meta.titleKey),
    current: true,
  })

  return crumbs
}

// ================= 全局关联内容速览抽屉栈 (最多 2 层叠加) =================
export const drawerState = reactive<{
  open: boolean
  stack: DrawerEntity[]
}>({
  open: false,
  stack: [],
})

export function openEntityDrawer(entity: DrawerEntity, router?: Router) {
  // 若已达 2 层抽屉上限，第 3 层直接转为路由跳转
  if (drawerState.open && drawerState.stack.length >= 2 && router) {
    const targetUrl = entityRouteUrl(entity)
    if (targetUrl) {
      drawerState.open = false
      drawerState.stack = []
      router.push(targetUrl)
      return
    }
  }
  const existingIdx = drawerState.stack.findIndex(
    (x) => x.type === entity.type && ((x.id && x.id === entity.id) || (x.code && x.code === entity.code))
  )
  if (existingIdx !== -1) {
    drawerState.stack = drawerState.stack.slice(0, existingIdx + 1)
  } else {
    drawerState.stack.push(entity)
  }
  drawerState.open = true
}

export function popEntityDrawer() {
  if (drawerState.stack.length > 1) {
    drawerState.stack.pop()
  } else {
    closeEntityDrawer()
  }
}

export function closeEntityDrawer() {
  drawerState.open = false
  drawerState.stack = []
}

export function entityRouteUrl(entity: DrawerEntity): string {
  if (!entity.id) return ''
  switch (entity.type) {
    case 'requirement':
      return `/requirement/${entity.id}`
    case 'testcase':
      return `/testcase/${entity.id}`
    case 'defect':
      return `/defect/${entity.id}`
    case 'code':
      return `/code/${entity.id}`
    default:
      return ''
  }
}

// ================= 全局命令搜索面板开关 =================
/** After soft deletion, remove route and drawer titles from the old scope.
 * Legacy entity tabs do not carry a reliably validated project ID. Drop those
 * tabs conservatively instead of displaying a deleted requirement/case title. */
export function forgetDeletedProjectNavigation(projectId: number) {
  const belongs = (item: NavStackItem) => {
    const segs=item.path.split('/').filter(Boolean)
    if (['requirement','testcase','defect','code'].includes(segs[0])) return true
    return segs.length>=2 && Number(segs[1])===projectId
  }
  navStack.value=navStack.value.filter(item=>!belongs(item))
  footprintTabs.value=footprintTabs.value.filter(item=>!belongs(item))
  activePageEntityTitle.value=''
  drawerState.open=false
  drawerState.stack=[]
  persistStack();persistFootprints()
}

export function pruneInvisibleProjectNavigation(validIds: number[]) {
  const ids=new Set(validIds)
  const visible=(item:NavStackItem)=>{
    const parts=item.path.split('/').filter(Boolean)
    if(entityHeads.has(parts[0]))return !!item.projectId && ids.has(item.projectId)
    if(parts.length>=2 && Number(parts[1])>0)return ids.has(Number(parts[1]))
    return true
  }
  navStack.value=navStack.value.filter(visible)
  footprintTabs.value=footprintTabs.value.filter(visible)
  persistStack();persistFootprints()
}

export const commandPaletteOpen = ref(false)
