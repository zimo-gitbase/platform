import { createRouter, createWebHistory } from 'vue-router'
import MyWorkbench from './views/MyWorkbench.vue'
import TraceabilityMatrix from './views/TraceabilityMatrix.vue'
import RequirementDetail from './views/RequirementDetail.vue'
import TestCaseDetail from './views/TestCaseDetail.vue'
import CodeEditor from './views/CodeEditor.vue'
import DefectDetail from './views/DefectDetail.vue'
import Report from './views/Report.vue'
import Discovery from './views/Discovery.vue'
import Plans from './views/Plans.vue'
import Security from './views/Security.vue'
import Perf from './views/Perf.vue'
import Chaos from './views/Chaos.vue'
import Login from './views/Login.vue'
import Elements from './views/Elements.vue'
import TestData from './views/TestData.vue'
import Pipeline from './views/Pipeline.vue'
import Knowledge from './views/Knowledge.vue'
import Environment from './views/Environment.vue'
import CapabilityAudit from './views/CapabilityAudit.vue'
import Effectiveness from './views/Effectiveness.vue'
import Benchmark from './views/Benchmark.vue'
import Members from './views/Members.vue'
import IsoProcess from './views/IsoProcess.vue'
import Maintenance from './views/Maintenance.vue'
import { api, getToken } from './api'
import { recordRouteTransition } from './navigation'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/login', component: Login },
    { path: '/', component: MyWorkbench },
    { path: '/matrix/:projectId', component: TraceabilityMatrix },
    { path: '/requirement/:id', component: RequirementDetail },
    { path: '/testcase/:id', component: TestCaseDetail },
    { path: '/code/:artifactId', component: CodeEditor },
    { path: '/defect/:id', component: DefectDetail },
    { path: '/report/:projectId', component: Report },
    { path: '/discovery/:projectId', component: Discovery },
    { path: '/elements/:projectId', component: Elements },
    { path: '/testdata/:projectId', component: TestData },
    { path: '/plans/:projectId', component: Plans },
    { path: '/security/:projectId', component: Security },
    { path: '/perf/:projectId', component: Perf },
    { path: '/chaos/:projectId', component: Chaos },
    { path: '/pipeline/:projectId', component: Pipeline },
    { path: '/knowledge/:projectId', component: Knowledge },
    { path: '/environment/:projectId', component: Environment },
    { path: '/capability/:projectId', component: CapabilityAudit },
    { path: '/effectiveness/:projectId', component: Effectiveness },
    { path: '/benchmark/:projectId', component: Benchmark },
    { path: '/members/:projectId', component: Members },
    { path: '/iso/:projectId', component: IsoProcess },
    { path: '/maintenance/:projectId', component: Maintenance },
  ]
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
    return true  // 后端未连接时不拦，页面会给出连接提示
  }
})
router.afterEach((to, from) => {
  recordRouteTransition(to, from)
})
export default router
