// 平台 API 客户端：所有页面共用，接口契约见 backend/config/urls.py
const base = ''
function toQuery(params: Record<string, any> = {}): string {
  const q = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== null && v !== '') q.set(k, String(v))
  const s = q.toString(); return s ? `?${s}` : ''
}
export function getToken() { return localStorage.getItem('platform_token') || '' }

export async function fetchPageShot(pid: number, pageId: number): Promise<string> {
  const resp = await fetch(`/api/projects/${pid}/elements/pages/${pageId}/screenshot`, {
    headers: { Authorization: `Bearer ${getToken()}` } })
  if (!resp.ok) throw new Error('该视图还没有截图')
  return URL.createObjectURL(await resp.blob())
}
export async function downloadTrace(resultId: number): Promise<void> {
  const resp = await fetch(`/api/executions/results/${resultId}/trace`, {
    headers: { Authorization: `Bearer ${getToken()}` } })
  if (!resp.ok) throw new Error('该执行没有可下载的 trace（仅 TS 执行生成，且执行服务需在运行）')
  const url = URL.createObjectURL(await resp.blob())
  const a = document.createElement('a')
  a.href = url; a.download = `trace-result-${resultId}.zip`; a.click()
  URL.revokeObjectURL(url)
}
export async function fetchPipelineReport(runId: number, format: 'html' | 'md'): Promise<{ blob: Blob, filename: string }> {
  const resp = await fetch(`/api/pipeline-runs/${runId}/report?format=${format}`, {
    headers: { Authorization: `Bearer ${getToken()}` } })
  if (!resp.ok) throw new Error('报告获取失败')
  const blob = await resp.blob()
  return { blob, filename: format === 'md' ? `pipeline-report-${runId}.md` : `pipeline-report-${runId}.html` }
}
export async function exportTraceability(pid: number): Promise<void> {
  const resp = await fetch(`/api/projects/${pid}/traceability/export`, {
    headers: { Authorization: `Bearer ${getToken()}` } })
  if (!resp.ok) throw new Error('追溯矩阵导出失败')
  const url = URL.createObjectURL(await resp.blob())
  const a = document.createElement('a')
  a.href = url; a.download = `traceability-${pid}.csv`; a.click()
  URL.revokeObjectURL(url)
}
export function saveSession(token: string, username: string) {
  localStorage.setItem('platform_token', token)
  localStorage.setItem('platform_username', username)
}
export function clearSession() {
  localStorage.removeItem('platform_token')
  localStorage.removeItem('platform_username')
}
async function req(path: string, options: RequestInit = {}) {
  let res: Response
  try {
    const headers: Record<string, string> = { 'Content-Type': 'application/json', ...((options.headers || {}) as any) }
    const token = getToken()
    if (token) headers['Authorization'] = 'Bearer ' + token
    res = await fetch(base + path, { ...options, headers })
  } catch (e) {
    throw new Error('无法连接后端（127.0.0.1:8000），请先在 platform 目录运行 sh start-dev.sh 启动后端，再刷新页面')
  }
  const data = await res.json().catch(() => ({}))
  if (res.status === 401 && !path.startsWith('/api/auth/')) {
    clearSession()
    if (location.pathname !== '/login') location.href = '/login'
    throw new Error('登录已失效，请重新登录')
  }
  if (!res.ok) throw new Error((data as any).error || `请求失败 ${res.status}`)
  return data
}
async function reqForm(path: string, form: FormData) {
  const headers: Record<string, string> = {}
  const token = getToken()
  if (token) headers['Authorization'] = 'Bearer ' + token
  const res = await fetch(base + path, { method: 'POST', body: form, headers })
  const data = await res.json().catch(() => ({}))
  if (!res.ok) throw new Error((data as any).error || `请求失败 ${res.status}`)
  return data
}
export const api = {
  projects: () => req('/api/projects/'),
  createProject: (name: string, key: string) => req('/api/projects/', { method: 'POST', body: JSON.stringify({ name, key }) }),
  importRequirements: (pid: number, title: string, content: string) => req(`/api/projects/${pid}/requirements/import`, { method: 'POST', body: JSON.stringify({ title, content }) }),
  flows: (pid:number, tail = '', data?:object) => req(`/api/projects/${pid}/flows${tail}`,
    data === undefined ? {} : {method:'POST',body:JSON.stringify(data)}),
  behaviorReviews: (pid: number) => req(`/api/projects/${pid}/behavior-reviews`),
  reviewAssets: (pid: number, kind: string, offset: number) => req(`/api/projects/${pid}/behavior-reviews/assets?kind=${kind}&offset=${offset}`),
  importBehaviorReviews: (pid: number, body: object) => req(`/api/projects/${pid}/behavior-reviews`, { method: 'POST', body: JSON.stringify(body) }),
  behaviorReview: (pid: number, id: number) => req(`/api/projects/${pid}/behavior-reviews/${id}`),
  saveBehaviorReview: (pid: number, id: number, revision: number, decision: object) =>
    req(`/api/projects/${pid}/behavior-reviews/${id}`, { method: 'POST', body: JSON.stringify({ revision, decision }) }),
  publishBehaviorReview: (pid: number, id: number, revision: number) =>
    req(`/api/projects/${pid}/behavior-reviews/${id}/publish`, { method: 'POST', body: JSON.stringify({ revision }) }),
  behaviorQuestions: (pid: number, id: number) =>
    req(`/api/projects/${pid}/behavior-reviews/${id}/questions`, { method: 'POST', body: '{}' }),
  requirement: (id: number) => req(`/api/requirements/${id}/`),
  upgradeRequirement: (id: number, content: string, note: string, autoRegen = true) => req(`/api/requirements/${id}/upgrade`, { method: 'POST', body: JSON.stringify({ content, change_note: note, auto_regen: autoRegen }) }),
  regenerateRequirement: (id: number, body: any = {}) => req(`/api/requirements/${id}/regenerate`, { method: 'POST', body: JSON.stringify(body) }),
  createTestcase: (pid: number, body: object) => req(`/api/projects/${pid}/testcases/`, { method: 'POST', body: JSON.stringify(body) }),
  testcase: (id: number) => req(`/api/testcases/${id}/`),
  reviewCase: (caseId: number, action: string, note: string, version: number) =>
    req(`/api/testcases/${caseId}/review`, { method: 'POST', body: JSON.stringify({ action, note, version }) }),
  generateCode: (caseId: number, body: object) => req(`/api/testcases/${caseId}/generate-code`, { method: 'POST', body: JSON.stringify(body) }),
  runTestcase: (caseId: number, baseUrl: string) => req(`/api/testcases/${caseId}/run`, { method: 'POST', body: JSON.stringify({ base_url: baseUrl }) }),
  runConcurrent: (caseId: number, baseUrl: string, n = 5) => req(`/api/testcases/${caseId}/run-concurrent`, { method: 'POST', body: JSON.stringify({ base_url: baseUrl, n }) }),
  generateAssertions: (pid: number, body: any) => req(`/api/projects/${pid}/assertions/generate`, { method: 'POST', body: JSON.stringify(body) }),
  applyAssertions: (caseId: number, rows: any[]) => req(`/api/testcases/${caseId}/assertions/apply`, { method: 'POST', body: JSON.stringify({ assertions: rows }) }),
  runAssertions: (caseId: number) => req(`/api/testcases/${caseId}/assertions/run`, { method: 'POST', body: '{}' }),
  exploratoryPlan: (pid: number, body: any) => req(`/api/projects/${pid}/exploratory/plan`, { method: 'POST', body: JSON.stringify(body) }),
  exploratoryRun: (pid: number, body: any) => req(`/api/projects/${pid}/exploratory/run`, { method: 'POST', body: JSON.stringify(body) }),
  generateScenarios: (pid: number, body: any = {}) => req(`/api/projects/${pid}/scenarios/generate`, { method: 'POST', body: JSON.stringify(body) }),
  scenarios: (pid: number) => req(`/api/projects/${pid}/scenarios/generate`),
  capabilityAudit: (pid: number) => req(`/api/projects/${pid}/capability-audit`),
  effectiveness: (pid: number) => req(`/api/projects/${pid}/effectiveness`),
  attributionBenchmark: (pid: number, labels: any[], minSamples?: number) =>
    req(`/api/projects/${pid}/benchmarks/attribution`,
        { method: 'POST', body: JSON.stringify(minSamples ? { labels, min_samples: minSamples } : { labels }) }),
  benchmarks: (pid: number) => req(`/api/projects/${pid}/benchmarks`),
  reproductions: (pid: number) => req(`/api/projects/${pid}/reproductions`),
  createReproduction: (pid: number, body: any) =>
    req(`/api/projects/${pid}/reproductions`, { method: 'POST', body: JSON.stringify(body) }),
  seedReproductions: (pid: number, defectCodes: string[] = []) =>
    req(`/api/projects/${pid}/reproductions`,
        { method: 'POST', body: JSON.stringify({ seed_from_defects: true, defect_codes: defectCodes }) }),
  runReproduction: (id: number, baseUrl = '') =>
    req(`/api/reproductions/${id}/run`, { method: 'POST', body: JSON.stringify(baseUrl ? { base_url: baseUrl } : {}) }),
  testPlan: (pid: number) => req(`/api/projects/${pid}/test-plan`),
  processAudit: (pid: number) => req(`/api/projects/${pid}/process-audit`),
  testLevels: (pid: number) => req(`/api/projects/${pid}/test-levels`),
  importTestLevels: (pid: number, body: any) => req(`/api/projects/${pid}/test-levels`, { method: 'POST', body: JSON.stringify(body) }),
  maintenance: () => req('/api/maintenance'),
  maintenanceBackup: (keep = 7) => req('/api/maintenance', { method: 'POST', body: JSON.stringify({ action: 'backup', keep }) }),
  maintenancePrune: (days = 30) => req('/api/maintenance', { method: 'POST', body: JSON.stringify({ action: 'prune', days }) }),
  projectMembers: (pid: number) => req(`/api/projects/${pid}/members`),
  addProjectMember: (pid: number, body: any) => req(`/api/projects/${pid}/members`, { method: 'POST', body: JSON.stringify(body) }),
  removeProjectMember: (pid: number, userId: number) => req(`/api/projects/${pid}/members`, { method: 'DELETE', body: JSON.stringify({ user_id: userId }) }),
  runPlatform: (caseId: number, body: any) => req(`/api/testcases/${caseId}/run-platform`, { method: 'POST', body: JSON.stringify(body) }),
  code: (artifactId: number) => req(`/api/code/${artifactId}/`),
  artifact: (artifactId: number) => req(`/api/code/${artifactId}/`),
  projectOverview: async (pid: number) => {
    const [rq, tc, df] = await Promise.all([
      req(`/api/projects/${pid}/requirements/`),
      req(`/api/projects/${pid}/testcases/`),
      req(`/api/projects/${pid}/defects/`),
    ])
    return {
      requirements: rq.requirements || [],
      testcases: tc.testcases || [],
      defects: df.defects || [],
    }
  },
  desktopElements: (pid: number) => req(`/api/projects/${pid}/elements/desktop`),
  captureDesktopElements: (pid: number, body: any) =>
    req(`/api/projects/${pid}/elements/desktop`, { method: 'POST', body: JSON.stringify(body) }),
  exportPageObject: (pid: number, pageId?: number, lang: string = 'python') =>
    req(`/api/projects/${pid}/elements/page-object${toQuery({ page_id: pageId, lang })}`),
  schedulerMissedRuns: () => req('/api/scheduler/missed-runs'),
  saveCode: (artifactId: number, content: string, note: string) => req(`/api/code/${artifactId}/save`, { method: 'POST', body: JSON.stringify({ content, change_note: note }) }),
  restoreCode: (artifactId: number, versionNo: number) => req(`/api/code/${artifactId}/restore`, { method: 'POST', body: JSON.stringify({ version_no: versionNo }) }),
  debugCode: (artifactId: number) => req(`/api/code/${artifactId}/debug`, { method: 'POST', body: '{}' }),
  matrix: (pid: number) => req(`/api/projects/${pid}/traceability`),
  defect: (id: number) => req(`/api/defects/${id}/`),
  assignDefect: (id: number, assignee: string) => req(`/api/defects/${id}/assign`, { method: 'POST', body: JSON.stringify({ assignee }) }),
  elements: (pid: number) => req(`/api/projects/${pid}/elements/`),
  crawlElements: (pid: number, body: any) => req(`/api/projects/${pid}/elements/crawl`, { method: 'POST', body: JSON.stringify(body) }),
  deleteElementPage: (pid: number, pageId: number) => req(`/api/projects/${pid}/elements/pages/${pageId}/delete`, { method: 'POST', body: '{}' }),
  deleteNavigationElements: (pid: number) => req(`/api/projects/${pid}/elements/navigation/delete-all`, { method: 'POST', body: '{}' }),
  deleteAllElements: (pid: number) => req(`/api/projects/${pid}/elements/delete-all`, { method: 'POST', body: '{}' }),
  crawlJob: (pid: number, jid: number) => req(`/api/projects/${pid}/elements/crawl/${jid}`),
  crawlCancel: (pid: number, jid: number) => req(`/api/projects/${pid}/elements/crawl/${jid}/cancel`, { method: 'POST', body: '{}' }),
  discover: (pid: number, body: any) => req(`/api/projects/${pid}/discover/`, { method: 'POST', body: JSON.stringify(body) }),
  discoverPath: (pid: number, path: string) => req(`/api/projects/${pid}/discover/`, { method: 'POST', body: JSON.stringify({ path }) }),
  aiCases: (reqId: number, body: any = {}) => req(`/api/requirements/${reqId}/ai-cases`, { method: 'POST', body: JSON.stringify(body) }),
  aiTriage: (defectId: number, body: any = {}) => req(`/api/defects/${defectId}/ai-triage`, { method: 'POST', body: JSON.stringify(body) }),
  aiCoveragePlan: (pid: number, body: any = {}) => req(`/api/projects/${pid}/ai-coverage-plan`, { method: 'POST', body: JSON.stringify(body) }),
  knowledge: (pid: number, params = '') => req(`/api/projects/${pid}/knowledge` + (params ? '?' + params : '')),
  rebuildKnowledge: (pid: number, body: any = {}) => req(`/api/projects/${pid}/knowledge/rebuild`, { method: 'POST', body: JSON.stringify(body) }),
  knowledgeSearch: (pid: number, q: string) => req(`/api/projects/${pid}/knowledge/search?q=${encodeURIComponent(q)}`),
  knowledgeVersions: (pid: number) => req(`/api/projects/${pid}/knowledge/versions`),
  createCoverageJob: (pid: number, body: any) => req(`/api/projects/${pid}/coverage-jobs`, { method: 'POST', body: JSON.stringify(body) }),
  coverageJob: (jobId: number) => req(`/api/coverage-jobs/${jobId}`),
  cancelCoverageJob: (jobId: number) => req(`/api/coverage-jobs/${jobId}/cancel`, { method: 'POST', body: '{}' }),
  listCoverageJobs: (pid: number) => req(`/api/projects/${pid}/coverage-jobs`),
  riskRanking: (pid: number, limit = 30) => req(`/api/projects/${pid}/risk-ranking?limit=${limit}`),
  releaseDecision: (pid: number, body: any = {}) => req(`/api/projects/${pid}/release-decision`, { method: 'POST', body: JSON.stringify(body) }),
  latestRelease: (pid: number) => req(`/api/projects/${pid}/release-decision`),
  gate: (pid: number, minCoverage = 0.8) => req(`/api/projects/${pid}/gate?min_coverage=${minCoverage}`),
  gateSchedule: (pid: number) => req(`/api/projects/${pid}/gate-schedule`),
  standardReport: (pid: number) => req(`/api/projects/${pid}/standard-report`),
  environmentCheck: (pid: number, params: any = {}) => { const q = new URLSearchParams(params).toString(); return req(`/api/projects/${pid}/environment-check` + (q ? '?' + q : '')) },
  updateGateSchedule: (pid: number, body: any) => req(`/api/projects/${pid}/gate-schedule`, { method: 'POST', body: JSON.stringify(body) }),
  taskChecks: (pid: number) => req(`/api/projects/${pid}/task-checks`),
  createTaskCheck: (pid: number, body: any) => req(`/api/projects/${pid}/task-checks`, { method: 'POST', body: JSON.stringify(body) }),
  runTaskCheck: (id: number) => req(`/api/task-checks/${id}/run`, { method: 'POST', body: '{}' }),
  deleteTaskCheck: (id: number) => req(`/api/task-checks/${id}`, { method: 'DELETE' }),
  entityGraph: (pid: number) => req(`/api/projects/${pid}/entity-graph`),
  stackProfile: (pid: number) => req(`/api/projects/${pid}/stack-profile`),
  designSummary: (pid: number) => req(`/api/projects/${pid}/design-summary`),
  executionCapabilities: (pid: number) => req(`/api/projects/${pid}/execution-capabilities`),
  aiFlows: (pid: number) => req(`/api/projects/${pid}/ai-flows`),
  generateFlows: (pid: number, body: any = {}) => req(`/api/projects/${pid}/ai-flows`, { method: 'POST', body: JSON.stringify(body) }),
  aiAttribute: (resultId: number) => req(`/api/executions/results/${resultId}/ai-attribute`, { method: 'POST', body: '{}' }),
  auditLogs: (params: string) => req('/api/audit-logs?' + params),
  refreshFixSuggestion: (defectId: number) => req(`/api/defects/${defectId}/fix-suggestion`, { method: 'POST', body: '{}' }),
  listDiscovered: (pid: number) => req(`/api/projects/${pid}/discover/`),
  apiContract: (pid: number) => req(`/api/projects/${pid}/api-contract`),
  listPerfRuns: (pid: number) => req(`/api/projects/${pid}/perf-runs`),
  createPerfRun: (pid: number, body: any) => req(`/api/projects/${pid}/perf-runs`, { method: 'POST', body: JSON.stringify(body) }),
  listSecurityRuns: (pid: number) => req(`/api/projects/${pid}/security-runs`),
  createSecurityRun: (pid: number, body: any) => req(`/api/projects/${pid}/security-runs`, { method: 'POST', body: JSON.stringify(body) }),
  getSecurityBaselines: (pid: number) => req(`/api/projects/${pid}/security-baseline`),
  setSecurityBaseline: (pid: number, body: any) => req(`/api/projects/${pid}/security-baseline`, { method: 'POST', body: JSON.stringify(body) }),
  analyzeSecurityRun: (runId: number) => req(`/api/security-runs/${runId}/ai-analyze`, { method: 'POST' }),
  assistantChat: (body: any) => req('/api/assistant/chat', { method: 'POST', body: JSON.stringify(body) }),
  listApiFuzz: (pid: number) => req(`/api/projects/${pid}/api-fuzz`),
  createApiFuzz: (pid: number, body: any) => req(`/api/projects/${pid}/api-fuzz`, { method: 'POST', body: JSON.stringify(body) }),
  cancelApiFuzz: (pid: number, runId: number) => req(`/api/projects/${pid}/api-fuzz/${runId}/cancel`, { method: 'POST', body: '{}' }),
  schedulerStatus: () => req(`/api/scheduler/status`),
  listEnvRecipes: (pid: number) => req(`/api/projects/${pid}/env-recipes`),
  createEnvRecipe: (pid: number, body: any) => req(`/api/projects/${pid}/env-recipes`, { method: 'POST', body: JSON.stringify(body) }),
  envRecipeAction: (rid: number, action: string, body: any = {}) => req(`/api/env-recipes/${rid}/${action}`, { method: 'POST', body: JSON.stringify(body) }),
  listChaosRuns: (pid: number) => req(`/api/projects/${pid}/chaos-runs`),
  createChaosRun: (pid: number, body: any) => req(`/api/projects/${pid}/chaos-runs`, { method: 'POST', body: JSON.stringify(body) }),
  generateCasesFromApis: (pid: number, body: any) => req(`/api/projects/${pid}/discover/generate-cases`, { method: 'POST', body: JSON.stringify(body) }),
  genCasesFromRequirement: (rid: number) => req(`/api/requirements/${rid}/generate-cases`, { method: 'POST', body: '{}' }),
  createPlan: (pid: number, body: any) => req(`/api/projects/${pid}/plans/`, { method: 'POST', body: JSON.stringify(body) }),
  listPlans: (pid: number) => req(`/api/projects/${pid}/plans/`),
  setPlanSchedule: (planId: number, body: any) => req(`/api/plans/${planId}/schedule`, { method: 'POST', body: JSON.stringify(body) }),
  authMe: () => req('/api/auth/me'),
  authSetup: (username: string, pwd: string) => req('/api/auth/setup', { method: 'POST', body: JSON.stringify({ username, password: pwd }) }),
  authLogin: (username: string, pwd: string) => req('/api/auth/login', { method: 'POST', body: JSON.stringify({ username, password: pwd }) }),
  authResetPassword: (username: string, pwd: string) => req('/api/auth/reset-password', { method: 'POST', body: JSON.stringify({ username, password: pwd }) }),
  authLogout: () => req('/api/auth/logout', { method: 'POST', body: '{}' }),
  authUsers: () => req('/api/auth/users'),
  createUser: (body: any) => req('/api/auth/users', { method: 'POST', body: JSON.stringify(body) }),
  generateCaseFromElements: (pid: number, body: any) => req(`/api/projects/${pid}/elements/generate-case`, { method: 'POST', body: JSON.stringify(body) }),
  importPostman: (pid: number, collection: string) => req(`/api/projects/${pid}/discover/postman`, { method: 'POST', body: JSON.stringify({ collection }) }),
  testdataList: (pid: number) => req(`/api/projects/${pid}/testdata/`),
  testdataGenerate: (pid: number, body: any) => req(`/api/projects/${pid}/testdata/`, { method: 'POST', body: JSON.stringify(body) }),
  testdataDetail: (id: number) => req(`/api/testdata/${id}/`),
  testdataCleanup: (pid: number, body: any) => req(`/api/projects/${pid}/testdata/cleanup`, { method: 'POST', body: JSON.stringify(body) }),
  importRequirementsFile: (pid: number, file: File) => { const f = new FormData(); f.append('file', file); return reqForm(`/api/projects/${pid}/requirements/import`, f) },
  runPlan: (planId: number, body: any) => req(`/api/plans/${planId}/run`, { method: 'POST', body: JSON.stringify(body) }),
  securityScan: (pid: number, body: any) => req(`/api/projects/${pid}/security/scan`, { method: 'POST', body: JSON.stringify(body) }),
  provisionEnv: (pid: number) => req(`/api/projects/${pid}/environments/provision`, { method: 'POST', body: '{}' }),
  envCheck: (pid: number, body: any) => req(`/api/projects/${pid}/environments/check`, { method: 'POST', body: JSON.stringify(body) }),
  submitExternal: (did: number) => req(`/api/defects/${did}/submit-external`, { method: 'POST', body: '{}' }),
  report: (pid: number) => req(`/api/projects/${pid}/report/`),
  health: () => req('/api/health/'),
  reverseRequirements: (pid: number) => req(`/api/projects/${pid}/requirements/reverse-jobs`),
  startReverseRequirements: (pid: number, body: any) => req(`/api/projects/${pid}/requirements/reverse-jobs`, { method: 'POST', body: JSON.stringify(body) }),
  cancelReverseRequirements: (pid: number, id: number) => req(`/api/projects/${pid}/requirements/reverse-jobs/${id}/cancel`, { method: 'POST', body: '{}' }),
  reverseRequirementsDocument: (pid: number, id: number) => req(`/api/projects/${pid}/requirements/reverse-jobs/${id}/document`),
  listRequirements: (pid: number) => req(`/api/projects/${pid}/requirements/`),
  createRequirement: (pid: number, body: { title: string; content?: string; acceptance_criteria?: string; module?: string }) =>
    req(`/api/projects/${pid}/requirements/`, { method: 'POST', body: JSON.stringify(body) }),
  discoverBlackboxRequirements: (pid: number, body: { dry_run?: boolean; use_llm?: boolean; sources?: string[] } = {}) =>
    req(`/api/projects/${pid}/requirements/discover-blackbox`, { method: 'POST', body: JSON.stringify(body) }),
  listTestcases: (pid: number, params: Record<string, any> = {}) =>
    req(`/api/projects/${pid}/testcases/${toQuery(params)}`),
  listDefects: (pid: number, params: Record<string, any> = {}) =>
    req(`/api/projects/${pid}/defects/${toQuery(params)}`),
  createDefect: (pid: number, body: { title: string; severity?: string; description?: string; reproduce_steps?: string[] | string; module?: string }) =>
    req(`/api/projects/${pid}/defects/`, { method: 'POST', body: JSON.stringify(body) }),
  setAssetModule: (pid: number, kind: 'requirement' | 'testcase' | 'defect', id: number, module: string) =>
    req(`/api/projects/${pid}/set-module`, { method: 'POST', body: JSON.stringify({ kind, id, module }) }),
  updateDefectStatus: (defectId: number, status: string, note = '') =>
    req(`/api/defects/${defectId}/status`, { method: 'POST', body: JSON.stringify({ status, note }) }),
  listPipelineRuns: (pid: number) => req(`/api/projects/${pid}/pipeline-runs`),
  createPipelineRun: (pid: number, body: any) => req(`/api/projects/${pid}/pipeline-runs`, { method: 'POST', body: JSON.stringify(body) }),
  pipelineRun: (id: number) => req(`/api/pipeline-runs/${id}`),
  createSupervisorBrief: (pid: number, body: any) => req(`/api/projects/${pid}/supervisor/brief`, { method: 'POST', body: JSON.stringify(body) }),
  listSupervisorBriefs: (pid: number) => req(`/api/projects/${pid}/supervisor/briefs`),
  listAuditLogs: (params: Record<string, any> = {}) => {
    const q = new URLSearchParams(Object.fromEntries(Object.entries(params).filter(([, v]) => v !== undefined && v !== null && v !== ''))).toString()
    return req(q ? `/api/audit-logs?${q}` : '/api/audit-logs')
  },
  requirementEvidences: (rid: number) => req(`/api/requirements/${rid}/evidences`),
  requirementReviewIssues: (rid: number) => req(`/api/requirements/${rid}/review-issues`),
  updateReviewIssue: (issueId: number, status: string) => req(`/api/requirements/review-issues/${issueId}`, { method: 'PATCH', body: JSON.stringify({ status }) }),
  requirementDriftAlerts: (rid: number) => req(`/api/requirements/${rid}/drift-alerts`),
  requirementClarifications: (rid: number) => req(`/api/requirements/${rid}/clarifications`),
  answerClarification: (cardId: number, answer: string) => req(`/api/requirements/clarifications/${cardId}`, { method: 'PATCH', body: JSON.stringify({ answer }) }),
  listRepoSources: (pid: number) => req(`/api/projects/${pid}/repo-sources`),
  createRepoSource: (pid: number, body: any) => req(`/api/projects/${pid}/repo-sources`, { method: 'POST', body: JSON.stringify(body) }),
  updateRepoSource: (pid: number, sid: number, body: any) => req(`/api/projects/${pid}/repo-sources/${sid}`, { method: 'PATCH', body: JSON.stringify(body) }),
  deleteRepoSource: (pid: number, sid: number) => req(`/api/projects/${pid}/repo-sources/${sid}`, { method: 'DELETE' }),
  testRepoSource: (pid: number, sid: number) => req(`/api/projects/${pid}/repo-sources/${sid}/test`, { method: 'POST', body: '{}' }),
  startRequirementMining: (pid: number, body: any) => req(`/api/projects/${pid}/requirements/mine`, { method: 'POST', body: JSON.stringify(body) }),
  listMiningRuns: (pid: number) => req(`/api/projects/${pid}/requirements/mining-runs`),
  miningRunDetail: (runId: number) => req(`/api/requirements/mining-runs/${runId}`),
  cancelMiningRun: (runId: number) => req(`/api/requirements/mining-runs/${runId}/cancel`, { method: 'POST', body: '{}' }),
  applyMiningRun: (
    runId: number,
    opts?: string[] | { selected_origin_keys?: string[]; only_confirmed?: boolean; archive_previous?: boolean },
  ) => {
    const payload = Array.isArray(opts)
      ? { selected_origin_keys: opts }
      : (opts || {})
    return req(`/api/requirements/mining-runs/${runId}/apply`, {
      method: 'POST',
      body: JSON.stringify(payload),
    })
  },
  listRequirementDocuments: (pid: number) => req(`/api/projects/${pid}/requirements/documents`),
  requirementDocumentDetail: (docId: number) => req(`/api/requirements/documents/${docId}`),
  miningRunPrd: (runId: number) => req(`/api/requirements/mining-runs/${runId}/prd`),
}

export async function downloadMiningPrd(runId: number): Promise<void> {
  const resp = await fetch(`/api/requirements/mining-runs/${runId}/prd?download=1`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  })
  if (!resp.ok) throw new Error('PRD 下载失败')
  const url = URL.createObjectURL(await resp.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = `prd-run-${runId}.md`
  a.click()
  URL.revokeObjectURL(url)
}

export async function downloadRequirementDocument(docId: number): Promise<void> {
  const resp = await fetch(`/api/requirements/documents/${docId}?download=1`, {
    headers: { Authorization: `Bearer ${getToken()}` },
  })
  if (!resp.ok) throw new Error('PRD 文档下载失败')
  const url = URL.createObjectURL(await resp.blob())
  const a = document.createElement('a')
  a.href = url
  a.download = `prd-doc-${docId}.md`
  a.click()
  URL.revokeObjectURL(url)
}
