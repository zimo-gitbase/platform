import { createRouter, createWebHistory } from 'vue-router'
import { api, getToken } from './api'
import { recordRouteTransition } from './navigation'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: () => import('./views/Login.vue') },
    { path: '/onboarding', component: () => import('./views/Onboarding.vue') },
    { path: '/', component: () => import('./views/MyWorkbench.vue') },
    { path: '/flow-lab/:projectId', name: 'flow-lab', component: () => import('./views/FlowLab.vue') },
    { path: '/behavior-review/:projectId', name: 'behavior-review', component: () => import('./views/BehaviorReview.vue') },
    { path: '/matrix/:projectId', component: () => import('./views/TraceabilityMatrix.vue') },
    { path: '/requirement/:id', component: () => import('./views/RequirementDetail.vue') },
    { path: '/testcase/:id', component: () => import('./views/TestCaseDetail.vue') },
    { path: '/code/:artifactId', component: () => import('./views/CodeEditor.vue') },
    { path: '/defect/:id', component: () => import('./views/DefectDetail.vue') },
    { path: '/report/:projectId', component: () => import('./views/Report.vue') },
    { path: '/discovery/:projectId', component: () => import('./views/Discovery.vue') },
    { path: '/test-mgmt/:projectId/:tab?', component: () => import('./views/TestManagement.vue') },
    { path: '/elements/:projectId', component: () => import('./views/Elements.vue') },
    { path: '/testdata/:projectId', component: () => import('./views/TestData.vue') },
    { path: '/plans/:projectId', component: () => import('./views/Plans.vue') },
    { path: '/security/:projectId', component: () => import('./views/Security.vue') },
    { path: '/perf/:projectId', component: () => import('./views/Perf.vue') },
    { path: '/chaos/:projectId', component: () => import('./views/Chaos.vue') },
    { path: '/pipeline/:projectId', component: () => import('./views/Pipeline.vue') },
    { path: '/knowledge/:projectId', component: () => import('./views/Knowledge.vue') },
    { path: '/environment/:projectId', component: () => import('./views/Environment.vue') },
    { path: '/capability/:projectId', component: () => import('./views/CapabilityAudit.vue') },
    { path: '/effectiveness/:projectId', component: () => import('./views/Effectiveness.vue') },
    { path: '/benchmark/:projectId', component: () => import('./views/Benchmark.vue') },
    { path: '/members/:projectId', component: () => import('./views/Members.vue') },
    { path: '/iso/:projectId', component: () => import('./views/IsoProcess.vue') },
    { path: '/maintenance/:projectId', component: () => import('./views/Maintenance.vue') },
  ],
})

let meCache: any = null
router.beforeEach(async (to) => {
  if (to.path === '/login') return true
  if (getToken()) return true
  try {
    if (!meCache) meCache = await api.authMe()
    if (meCache.auth_required) return '/login'
    return true
  } catch {
    return true // 后端未连接时不拦，页面会给出连接提示
  }
})

router.afterEach((to, from) => {
  recordRouteTransition(to, from)
})
export default router
