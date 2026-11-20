/**
 * 自研轻量 i18n（不引 vue-i18n，package.json 不加依赖）
 * ------------------------------------------------------------------
 * 对外 API：
 *   t(key, vars?)  取文案；内部读 lang.value，因此在 computed / 模板中调用会自动随语言切换重渲染
 *   setLang('zh' | 'en')  切换语言并写入 localStorage('platform_lang')
 *   lang           当前语言（vue ref，可直接用于模板 :class / v-if）
 *   messages       两套字典原文（zh / en），供调试或缺省回退
 *
 * 回退策略：key 在 en 字典缺失时回退 zh；zh 也缺时直接返回 key 本身（便于发现漏配）。
 *
 * 覆盖范围（只翻译「核心导航 + 少数核心页面」文案）：
 *   已覆盖：
 *     - App.vue：品牌名/副标题、侧边栏 4 个分组标题、18 个导航项、主流程 5 步、
 *               顶栏（当前项目、服务状态、AI 助手、身份菜单/退出登录）、面包屑页面名
 *     - Login.vue：登录/初始化 Owner 两种模式的主标题、副标题、字段名、占位符、提交按钮、页脚
 *     - MyWorkbench.vue：页面标题/面包屑/副标题、三个主按钮（导入需求/新建用例/新建项目）、
 *               项目上下文条上的两个按钮（项目报告/追溯矩阵）
 *     - Effectiveness.vue：页面标题/面包屑、重新评估按钮、5 个汇总标签、分组表与缺口表表头、
 *               缺口链接与「复制编号」交互文案、页脚口径说明
 *     - Report.vue：页面标题/面包屑/副标题、PageHeader 上 6 个主按钮
 *     - TestCaseDetail.vue：页面标题前缀/面包屑、规格元信息标签、三个区块标题、打开代码按钮
 *     - 公共按钮：刷新 / 下载 / 保存 / 取消 / 执行 / 返回 / 复制
 *   未覆盖（仍为中文原文，按需再迁移）：
 *     CapabilityAudit.vue、IsoProcess.vue、Maintenance.vue、Members.vue、Knowledge.vue、
 *     Environment.vue、Discovery.vue、Elements.vue、TestData.vue、Plans.vue、Pipeline.vue、
 *     Security.vue、Perf.vue、Chaos.vue、TraceabilityMatrix.vue、RequirementDetail.vue、
 *     DefectDetail.vue、CodeEditor.vue 的页内正文；
 *     上述页面在顶栏面包屑里的「页面名」已随 App.vue 的 TITLES 走 t()，
 *     但页内 PageHeader 的 title/crumb/正文仍是中文。
 *     表单校验提示、后端返回的错误文案、Element Plus 内置组件文案（日期选择器等）也不在范围内。
 * ------------------------------------------------------------------
 */
import { ref } from 'vue'

export type Lang = 'zh' | 'en'

const STORAGE_KEY = 'platform_lang'

const zh = {
  // ---------------- 侧边栏导航 ----------------
  'nav.group.overview': '概览',
  'nav.group.assets': '准备资产',
  'nav.group.execute': '执行与验证',
  'nav.group.conclusion': '质量结论',

  // 导航项与页面标题共用（App.vue 的 TITLES 也走这套 key）
  'page.workbench': '工作台',
  'page.knowledge': '项目知识',
  'page.environment': '环境准备',
  'page.members': '项目成员',
  'page.discovery': '接口发现',
  'page.elements': '元素库',
  'page.testdata': '数据工厂',
  'page.plans': '测试计划',
  'page.pipeline': '全流程测试',
  'page.security': '安全扫描',
  'page.perf': '性能检查',
  'page.chaos': '故障演练',
  'page.matrix': '追溯矩阵',
  'page.report': '测试报告',
  'page.capability': '能力自评',
  'page.effectiveness': '效果基准',
  'page.iso': 'ISO 过程',
  'page.maintenance': '运维',
  'page.requirement': '需求详情',
  'page.testcase': '用例详情',
  'page.defect': '缺陷详情',
  'page.code': '代码编辑器',

  // ---------------- 顶栏 / 外壳 ----------------
  'app.brand': '智能测试平台',
  'app.brandsub': '全流程质量闭环',
  'app.expand': '展开导航',
  'app.collapse': '收起导航',
  'app.currentProject': '当前项目',
  'app.selectProject': '选择项目',
  'app.noProjects': '还没有项目，右侧工作台可创建',
  'app.noProject': '未选择项目',
  'app.healthOk': '服务正常',
  'app.healthDown': '未连接',
  'app.healthOkTip': '后端服务正常',
  'app.healthDownTip': '后端未连接，请先运行 sh start-dev.sh',
  'app.aiAssistant': 'AI 助手',
  'app.owner': 'Owner · 单人全权',
  'app.logout': '退出登录',
  'app.flowTitle': '主流程',
  'app.flow.1': '导入需求',
  'app.flow.2': '生成用例',
  'app.flow.3': '生成代码',
  'app.flow.4': '执行与回归',
  'app.flow.5': '看报告定结论',
  'app.navHint': '选择项目后，全部功能导航会亮起。',
  'app.langSwitchTip': '切换界面语言',

  // ---------------- 公共按钮 ----------------
  'common.refresh': '刷新',
  'common.download': '下载',
  'common.save': '保存',
  'common.cancel': '取消',
  'common.run': '执行',
  'common.back': '返回',
  'common.copy': '复制',
  'common.copied': '已复制',
  'common.actions': '操作',

  // ---------------- 登录页 ----------------
  'login.brand': '智能测试平台',
  'login.heroLine1': '从需求到结论，',
  'login.heroLine2': '一条流水线跑完。',
  'login.heroSub': '解析 → 用例 → 生成 → 执行 → 缺陷 → 报告，全程可追溯。',
  'login.f1': '需求文档自动拆成可追溯条目',
  'login.f2': '用例一键生成，静态门禁后落版',
  'login.f3': '执行失败自动建 BUG，按指纹去重',
  'login.factTrace': '向追溯',
  'login.factEngines': '安全引擎',
  'login.factStages': '阶段全流程',
  'login.setupTitle': '创建 Owner 账号',
  'login.loginTitle': '登录',
  'login.setupSub': '系统还没有账号，第一个账号自动成为 Owner。',
  'login.loginSub': '使用你的平台账号继续。',
  'login.username': '用户名',
  'login.password': '密码',
  'login.usernamePh': '如 steven',
  'login.passwordPh': '至少 6 位',
  'login.submitLogin': '登录',
  'login.submitSetup': '创建并登录',
  'login.footer': '登录状态保存在本机浏览器；接口令牌只以 SHA-256 形式存于服务端。',

  // ---------------- 工作台 ----------------
  'wb.title': '工作台',
  'wb.crumb': '概览 · 工作台',
  'wb.subWithProject': '当前项目的数据总览。切换项目用左侧项目选择器；建用例、导需求都会作用到当前项目。',
  'wb.subNoProject': '先建一个项目，或从左侧选择一个项目开始。',
  'wb.importReq': '导入需求',
  'wb.newCase': '新建用例',
  'wb.newProject': '新建项目',
  'wb.report': '项目报告',
  'wb.matrix': '追溯矩阵',

  // ---------------- 效果基准 ----------------
  'eff.title': '效果基准',
  'eff.crumb': '质量结论 · 效果基准',
  'eff.reassess': '重新评估',
  'eff.sumTotal': '历史缺陷',
  'eff.sumLink': '关联召回',
  'eff.sumAssertion': '断言召回',
  'eff.sumProxy': '代理召回',
  'eff.sumGap': '缺口',
  'eff.definitionHead': '口径（不冒充故障注入）',
  'eff.groupHead': '按来源分组',
  'eff.colGroup': '来源',
  'eff.colDefects': '缺陷',
  'eff.colWithCase': '挂用例',
  'eff.colAssertion': '有断言',
  'eff.colExecuted': '执行过',
  'eff.colProxyRecall': '代理召回',
  'eff.gapHead': '缺口样本（缺用例或断言，优先补）',
  'eff.colCode': '编号',
  'eff.colSeverity': '级别',
  'eff.colStatus': '状态',
  'eff.noCase': '无用例',
  'eff.missingAssertion': '缺断言',
  'eff.copyCode': '复制编号',
  'eff.copied': '已复制编号 {code}',
  'eff.copyFailed': '复制失败，请手动选中编号复制',
  'eff.openReport': '打开报告缺陷分布',
  'eff.openDefect': '打开缺陷详情',
  'eff.drillHint': '「编号」可直接打开缺陷详情；也可复制编号到外部系统核对。',
  'eff.gapFoot': '缺口只列前 30 条；完整明细可通过接口 /api/projects/{pid}/effectiveness 获取。',

  // ---------------- 测试报告 ----------------
  'report.crumb': '质量结论',
  'report.title': '测试报告',
  'report.sub': '数据来自真实执行记录聚合，每条结果都带冻结的需求版本快照。先看结论，再看趋势，最后下钻到用例。',
  'report.isoButton': 'ISO 29119 报告',
  'report.gateCheck': '门禁检查',
  'report.releaseJudge': '发布判断',
  'report.aiPlan': 'AI 覆盖计划',
  'report.matrix': '追溯矩阵',
  'report.pipeline': '全流程测试',
  'report.defectsAnchorTip': '缺陷分布（效果基准的缺口从这里下钻）',

  // ---------------- 用例详情 ----------------
  'tcd.crumb': '用例 · 详情',
  'tcd.priority': '优先级',
  'tcd.type': '类型',
  'tcd.status': '状态',
  'tcd.version': '版本',
  'tcd.author': '作者',
  'tcd.origin': '来源',
  'tcd.tags': '标签',
  'tcd.preconditions': '前置条件',
  'tcd.dataChecks': '数据断言（设计）',
  'tcd.knowledgeRefs': '生成依据（项目知识库）',
  'tcd.steps': '测试步骤',
  'tcd.expected': '预期',
  'tcd.testCode': '测试代码',
  'tcd.openCode': '打开代码',
  'tcd.kindApi': '接口',
  'tcd.kindUi': 'UI',
  'tcd.kindApp': 'App',
}

const en: Record<keyof typeof zh, string> = {
  'nav.group.overview': 'Overview',
  'nav.group.assets': 'Prepare assets',
  'nav.group.execute': 'Run & verify',
  'nav.group.conclusion': 'Quality verdict',

  'page.workbench': 'Workbench',
  'page.knowledge': 'Project knowledge',
  'page.environment': 'Environment',
  'page.members': 'Members',
  'page.discovery': 'API discovery',
  'page.elements': 'Element library',
  'page.testdata': 'Data factory',
  'page.plans': 'Test plans',
  'page.pipeline': 'Full pipeline',
  'page.security': 'Security scan',
  'page.perf': 'Performance',
  'page.chaos': 'Chaos drills',
  'page.matrix': 'Traceability matrix',
  'page.report': 'Test report',
  'page.capability': 'Capability audit',
  'page.effectiveness': 'Effectiveness baseline',
  'page.iso': 'ISO process',
  'page.maintenance': 'Maintenance',
  'page.requirement': 'Requirement detail',
  'page.testcase': 'Case detail',
  'page.defect': 'Defect detail',
  'page.code': 'Code editor',

  'app.brand': 'Intelligent Test Platform',
  'app.brandsub': 'End-to-end quality loop',
  'app.expand': 'Expand navigation',
  'app.collapse': 'Collapse navigation',
  'app.currentProject': 'Current project',
  'app.selectProject': 'Select a project',
  'app.noProjects': 'No project yet — create one in the workbench',
  'app.noProject': 'No project selected',
  'app.healthOk': 'Service up',
  'app.healthDown': 'Disconnected',
  'app.healthOkTip': 'Backend service is healthy',
  'app.healthDownTip': 'Backend not connected — run sh start-dev.sh first',
  'app.aiAssistant': 'AI Assistant',
  'app.owner': 'Owner · Full control',
  'app.logout': 'Sign out',
  'app.flowTitle': 'Main flow',
  'app.flow.1': 'Import requirements',
  'app.flow.2': 'Generate cases',
  'app.flow.3': 'Generate code',
  'app.flow.4': 'Run & regress',
  'app.flow.5': 'Report the verdict',
  'app.navHint': 'Pick a project and every module lights up.',
  'app.langSwitchTip': 'Switch interface language',

  'common.refresh': 'Refresh',
  'common.download': 'Download',
  'common.save': 'Save',
  'common.cancel': 'Cancel',
  'common.run': 'Run',
  'common.back': 'Back',
  'common.copy': 'Copy',
  'common.copied': 'Copied',
  'common.actions': 'Actions',

  'login.brand': 'Intelligent Test Platform',
  'login.heroLine1': 'From requirement to verdict,',
  'login.heroLine2': 'in one pipeline.',
  'login.heroSub': 'Parse → cases → code → run → defects → report, traceable end to end.',
  'login.f1': 'Requirement docs split into traceable items',
  'login.f2': 'One-click case generation, gated before it lands',
  'login.f3': 'Failures create deduplicated bugs automatically',
  'login.factTrace': 'way traceability',
  'login.factEngines': 'security engines',
  'login.factStages': 'pipeline stages',
  'login.setupTitle': 'Create the Owner account',
  'login.loginTitle': 'Sign in',
  'login.setupSub': 'No account yet — the first one becomes the Owner.',
  'login.loginSub': 'Continue with your platform account.',
  'login.username': 'Username',
  'login.password': 'Password',
  'login.usernamePh': 'e.g. steven',
  'login.passwordPh': 'at least 6 characters',
  'login.submitLogin': 'Sign in',
  'login.submitSetup': 'Create & sign in',
  'login.footer': 'The session is kept in this browser; API tokens are stored server-side as SHA-256 only.',

  'wb.title': 'Workbench',
  'wb.crumb': 'Overview · Workbench',
  'wb.subWithProject': 'Data overview of the current project. Switch projects from the left picker; new cases and requirement imports apply to the current project.',
  'wb.subNoProject': 'Create a project first, or pick one on the left.',
  'wb.importReq': 'Import requirements',
  'wb.newCase': 'New case',
  'wb.newProject': 'New project',
  'wb.report': 'Project report',
  'wb.matrix': 'Traceability matrix',

  'eff.title': 'Effectiveness baseline',
  'eff.crumb': 'Quality verdict · Effectiveness baseline',
  'eff.reassess': 'Re-evaluate',
  'eff.sumTotal': 'Historical defects',
  'eff.sumLink': 'Link recall',
  'eff.sumAssertion': 'Assertion recall',
  'eff.sumProxy': 'Proxy recall',
  'eff.sumGap': 'Gaps',
  'eff.definitionHead': 'Definition (not fault injection)',
  'eff.groupHead': 'Grouped by source',
  'eff.colGroup': 'Source',
  'eff.colDefects': 'Defects',
  'eff.colWithCase': 'Has case',
  'eff.colAssertion': 'Has assertion',
  'eff.colExecuted': 'Executed',
  'eff.colProxyRecall': 'Proxy recall',
  'eff.gapHead': 'Gap samples (missing case or assertion — fix first)',
  'eff.colCode': 'Code',
  'eff.colSeverity': 'Severity',
  'eff.colStatus': 'Status',
  'eff.noCase': 'No case',
  'eff.missingAssertion': 'Missing assertion',
  'eff.copyCode': 'Copy code',
  'eff.copied': 'Copied defect code {code}',
  'eff.copyFailed': 'Copy failed — select the code and copy manually',
  'eff.openReport': 'Open defect breakdown in report',
  'eff.openDefect': 'Open defect detail',
  'eff.drillHint': 'Click a code to open defect detail. You can also copy the code for external systems.',
  'eff.gapFoot': 'Only the first 30 gaps are listed; get the full list from /api/projects/{pid}/effectiveness.',

  'report.crumb': 'Quality verdict',
  'report.title': 'Test report',
  'report.sub': 'Aggregated from real execution records; every result carries a frozen requirement-version snapshot. Read the verdict, then trends, then drill into cases.',
  'report.isoButton': 'ISO 29119 report',
  'report.gateCheck': 'Gate check',
  'report.releaseJudge': 'Release decision',
  'report.aiPlan': 'AI coverage plan',
  'report.matrix': 'Traceability matrix',
  'report.pipeline': 'Full pipeline',
  'report.defectsAnchorTip': 'Defect breakdown (drill down from the effectiveness baseline here)',

  'tcd.crumb': 'Case · Detail',
  'tcd.priority': 'Priority',
  'tcd.type': 'Type',
  'tcd.status': 'Status',
  'tcd.version': 'Version',
  'tcd.author': 'Author',
  'tcd.origin': 'Origin',
  'tcd.tags': 'Tags',
  'tcd.preconditions': 'Preconditions',
  'tcd.dataChecks': 'Data assertions (design)',
  'tcd.knowledgeRefs': 'Generated from (project knowledge)',
  'tcd.steps': 'Test steps',
  'tcd.expected': 'Expected',
  'tcd.testCode': 'Test code',
  'tcd.openCode': 'Open code',
  'tcd.kindApi': 'API',
  'tcd.kindUi': 'UI',
  'tcd.kindApp': 'App',
}

export const messages = { zh, en }

function readStoredLang(): Lang {
  try {
    return localStorage.getItem(STORAGE_KEY) === 'en' ? 'en' : 'zh'
  } catch {
    return 'zh'
  }
}

/** 当前语言；模板里可直接用 lang 做 :class 判断 */
export const lang = ref<Lang>(readStoredLang())

/** 取文案：vars 用 {name} 占位替换 */
export function t(key: string, vars?: Record<string, string | number>): string {
  const dict: Record<string, string> = messages[lang.value] || messages.zh
  let text = dict[key]
  if (text === undefined) text = (messages.zh as Record<string, string>)[key]
  if (text === undefined) return key
  if (!vars) return text
  return text.replace(/\{(\w+)\}/g, (m, k) => (vars[k] === undefined ? m : String(vars[k])))
}

/** 切换语言：更新 ref（触发重渲染）并持久化，无需刷新页面 */
export function setLang(next: Lang): void {
  lang.value = next === 'en' ? 'en' : 'zh'
  try {
    localStorage.setItem(STORAGE_KEY, lang.value)
    document.documentElement.setAttribute('lang', lang.value === 'en' ? 'en' : 'zh-CN')
  } catch {
    /* 隐私模式下 localStorage 不可写：本次会话内仍然生效 */
  }
}

/** 中/EN 来回切 */
export function toggleLang(): void {
  setLang(lang.value === 'zh' ? 'en' : 'zh')
}

export default { t, setLang, toggleLang, lang, messages }
