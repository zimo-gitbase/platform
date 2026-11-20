#!/usr/bin/env node
/**
 * insights 域契约自检：不连数据库，用 fake Prisma 注入 InsightsService，
 * 逐键比对 Django 三个接口的输出结构（键必须存在且完全一致），并断言若干真实取值。
 *
 * 用法（先构建，脚本只跑编译产物，不引入 ts-node）：
 *   cd api && npm run build && node scripts/check-insights.js
 *
 * 对应 Django 口径：
 *   effectiveness ← apps/projects/benchmark.py::historical_defect_recall
 *   test-plan     ← apps/projects/standards.py::build_test_plan
 *   process-audit ← apps/projects/standards.py::process_audit
 */
'use strict';
require('reflect-metadata');

const path = require('path');
const fs = require('fs');

const DIST = path.join(__dirname, '..', 'dist', 'insights', 'insights.service.js');
if (!fs.existsSync(DIST)) {
  console.error(`[check-insights] 缺少编译产物 ${DIST}\n先执行：cd api && npm run build`);
  process.exit(2);
}

const { InsightsService } = require(DIST);

// ---------------- fake 数据集（单项目 id=1） ----------------
const NOW = Date.now();
const DAY = 86400000;

const PROJECT = { id: 1, name: '演示项目', key: 'DEMO', owner: { username: 'steven' } };

const DEFECTS = [
  { id: 1, projectId: 1, code: 'BUG-1', title: '用例 TC-1 执行失败', severity: 'major', status: 'new', externalId: '' },
  { id: 2, projectId: 1, code: 'BUG-2', title: '[接口Fuzz] /api/orders 500', severity: 'critical', status: 'verified', externalId: '' },
  { id: 3, projectId: 1, code: 'BUG-3', title: '支付金额算错', severity: 'major', status: 'new', externalId: 'JIRA-9' },
  { id: 4, projectId: 1, code: 'BUG-4', title: '[安全] 反射型 XSS', severity: 'high', status: 'new', externalId: '' },
];

const CASES = [
  { id: 1, projectId: 1, code: 'TC-1', title: '登录', currentVersion: 1 },
  { id: 2, projectId: 1, code: 'TC-2', title: '支付', currentVersion: 2 },
];

const TESTCASE_VERSIONS = [
  { id: 1, testcaseId: 1, versionNo: 1, testData: { data_checks: [{ name: '余额', passed: true }] } },
  { id: 2, testcaseId: 2, versionNo: 2, testData: {} },
];

const ARTIFACTS = [
  { id: 1, testcaseId: 1, currentVersion: 1 },
  { id: 2, testcaseId: 2, currentVersion: 1 },
];

const CODE_VERSIONS = [
  { id: 1, artifactId: 1, versionNo: 1, content: 'def test_login():\n    assert resp.status_code == 200\n' },
  { id: 2, artifactId: 2, versionNo: 1, content: 'test("pay", async () => { await expect(page).toHaveTitle(/x/) })\n' },
];

const EXECUTIONS = [
  { id: 1, testcaseId: 1, status: 'failed', createdAt: new Date(NOW - DAY), evidence: { data_checks: [{ passed: false }] } },
];

const DEFECT_LINKS = [
  { id: 1, defectId: 1, testcaseId: 1 },
  { id: 2, defectId: 4, testcaseId: 2 },
];

const REQUIREMENT_LINKS = [{ id: 1, requirementId: 1, testcaseId: 1 }];

const ITERATIONS = [
  { id: 1, projectId: 1, name: 'Sprint 12', status: 'active', startDate: new Date('2026-11-01T00:00:00Z'), endDate: null },
];

const TEST_PLANS = [
  { id: 1, projectId: 1, name: '夜间回归', nextRunAt: new Date('2026-11-22T02:00:00Z'), scheduleEnabled: true },
  { id: 2, projectId: 1, name: '手工计划', nextRunAt: null, scheduleEnabled: false },
];

const SECURITY_RUNS = [
  { id: 1, projectId: 1, createdAt: new Date(NOW - DAY), findings: [{ severity: 'high' }, { severity: 'low' }] },
];

const inList = (args) => {
  const where = (args && args.where) || {};
  for (const key of Object.keys(where)) {
    const cond = where[key];
    if (cond && typeof cond === 'object' && Array.isArray(cond.in)) return cond.in;
  }
  return null;
};

const fake = {
  project: {
    async findUnique({ where }) { return where.id === PROJECT.id ? PROJECT : null; },
  },
  defect: {
    async findMany(args) {
      const ids = inList(args);
      return DEFECTS.filter((d) => d.projectId === 1 && (!ids || ids.includes(d.id)));
    },
  },
  caseDefectLink: {
    async findMany(args) {
      const ids = inList(args);
      return DEFECT_LINKS.filter((l) => !ids || ids.includes(l.defectId));
    },
  },
  testCase: {
    async count(args) {
      const ids = inList(args);
      return CASES.filter((c) => c.projectId === 1 && (!ids || ids.includes(c.id))).length;
    },
    async findMany(args) {
      const ids = inList(args);
      return CASES.filter((c) => !ids || ids.includes(c.id));
    },
  },
  testCaseVersion: {
    async findMany(args) {
      const ids = inList(args);
      return TESTCASE_VERSIONS.filter((v) => !ids || ids.includes(v.testcaseId));
    },
  },
  testCodeArtifact: {
    async findMany(args) {
      const ids = inList(args);
      return ARTIFACTS.filter((a) => !ids || ids.includes(a.testcaseId));
    },
  },
  codeVersion: {
    async findMany(args) {
      const ids = inList(args);
      return CODE_VERSIONS.filter((v) => !ids || ids.includes(v.artifactId));
    },
  },
  executionResult: {
    async count(args) {
      const ids = inList(args);
      return EXECUTIONS.filter((e) => !ids || ids.includes(e.testcaseId)).length;
    },
    async findMany(args) {
      const ids = inList(args);
      const where = (args && args.where) || {};
      const since = where.createdAt && where.createdAt.gte ? where.createdAt.gte : null;
      return EXECUTIONS.filter((e) => (!ids || ids.includes(e.testcaseId))
        && (!since || e.createdAt >= since));
    },
  },
  requirement: {
    async count() { return 5; },
  },
  requirementCaseLink: {
    async findMany(args) {
      const ids = inList(args);
      return REQUIREMENT_LINKS.filter((l) => !ids || ids.includes(l.requirementId));
    },
  },
  iteration: {
    async findMany(args) {
      const take = (args && args.take) || ITERATIONS.length;
      return ITERATIONS.slice(0, take);
    },
  },
  testPlan: {
    async findMany(args) {
      const take = (args && args.take) || TEST_PLANS.length;
      return TEST_PLANS.slice(0, take);
    },
  },
  securityRun: {
    async findFirst() {
      return SECURITY_RUNS.slice().sort((a, b) => b.createdAt - a.createdAt)[0] || null;
    },
  },
};

// ---------------- 断言工具 ----------------
let failures = 0;

function check(name, cond, detail) {
  if (cond) {
    console.log(`  ok   ${name}`);
  } else {
    failures += 1;
    console.error(`  FAIL ${name}${detail === undefined ? '' : ` → ${JSON.stringify(detail)}`}`);
  }
}

function keysOf(obj) {
  return Object.keys(obj).sort().join(',');
}

function sameKeys(name, obj, expected) {
  const actual = keysOf(obj || {});
  const want = expected.slice().sort().join(',');
  check(`${name} 键集合一致`, actual === want, { actual, want });
}

const EFFECTIVENESS_KEYS = ['definition', 'summary', 'groups', 'gaps', 'gap_total', 'rows'];
const EFFECTIVENESS_SUMMARY_KEYS = ['total', 'with_case', 'assertion_backed', 'executed',
  'proxy_detected', 'link_rate', 'assertion_rate', 'proxy_recall'];
const EFFECTIVENESS_GROUP_KEYS = ['group', 'total', 'with_case', 'assertion_backed', 'executed',
  'has_artifact', 'proxy_detected', 'proxy_recall'];
const EFFECTIVENESS_ROW_KEYS = ['id', 'code', 'title', 'severity', 'status', 'group', 'cases',
  'with_case', 'assertion_backed', 'has_artifact', 'executed'];

const TEST_PLAN_KEYS = ['standard', 'project', 'scope', 'references', 'levels', 'environments',
  'schedule', 'plans', 'entry_criteria', 'exit_criteria', 'roles', 'deliverables', 'risks',
  'limitations', 'markdown'];
const TEST_PLAN_SCOPE_KEYS = ['requirements', 'testcases', 'executions', 'platforms', 'capabilities'];
const TEST_PLAN_LEVEL_KEYS = ['level', 'covered', 'evidence', 'approach'];
const TEST_PLAN_SCHEDULE_KEYS = ['iteration', 'status', 'start', 'end'];
const TEST_PLAN_PLAN_KEYS = ['id', 'name', 'next_run', 'schedule_enabled'];
const TEST_PLAN_ROLE_KEYS = ['role', 'user'];

const PROCESS_AUDIT_KEYS = ['standard', 'rows', 'summary', 'note'];
const PROCESS_AUDIT_ROW_KEYS = ['clause', 'item', 'status', 'evidence'];
const PROCESS_AUDIT_SUMMARY_KEYS = ['supported', 'partial', 'missing', 'total'];

(async () => {
  const service = new InsightsService(fake);

  // ---------- effectiveness ----------
  console.log('\n[effectiveness] benchmark.historical_defect_recall');
  const eff = await service.effectiveness(1);
  sameKeys('顶层', eff, EFFECTIVENESS_KEYS);
  sameKeys('summary', eff.summary, EFFECTIVENESS_SUMMARY_KEYS);
  sameKeys('groups[0]', eff.groups[0], EFFECTIVENESS_GROUP_KEYS);
  sameKeys('rows[0]', eff.rows[0], EFFECTIVENESS_ROW_KEYS);
  check('rows 数 = 缺陷数', eff.rows.length === 4, eff.rows.length);
  check('summary.total = 4', eff.summary.total === 4, eff.summary.total);
  check('summary.with_case = 2', eff.summary.with_case === 2, eff.summary.with_case);
  check('summary.assertion_backed = 2', eff.summary.assertion_backed === 2, eff.summary.assertion_backed);
  check('summary.executed = 1', eff.summary.executed === 1, eff.summary.executed);
  check('summary.link_rate = 50', eff.summary.link_rate === 50, eff.summary.link_rate);
  check('gap_total = 2', eff.gap_total === 2, eff.gap_total);
  check('gaps 上限 30 且等于 gap_total', eff.gaps.length === Math.min(30, eff.gap_total), eff.gaps.length);
  check('分组=执行失败', eff.rows[0].group === '执行失败', eff.rows[0].group);
  check('分组=接口 Fuzz', eff.rows[1].group === '接口 Fuzz', eff.rows[1].group);
  check('分组=外部导入（externalId 兜底）', eff.rows[2].group === '外部导入', eff.rows[2].group);
  check('分组=安全扫描', eff.rows[3].group === '安全扫描', eff.rows[3].group);
  check('TC-1 断言来自 data_checks', eff.rows[0].assertion_backed === true, eff.rows[0]);
  check('TC-2 断言来自代码 expect 调用', eff.rows[3].assertion_backed === true, eff.rows[3]);
  check('TC-2 未执行', eff.rows[3].executed === false, eff.rows[3]);
  check('用例代码列表', JSON.stringify(eff.rows[0].cases) === JSON.stringify(['TC-1']), eff.rows[0].cases);

  // ---------- test-plan ----------
  console.log('\n[test-plan] standards.build_test_plan');
  const plan = await service.testPlan(1);
  sameKeys('顶层', plan, TEST_PLAN_KEYS);
  sameKeys('scope', plan.scope, TEST_PLAN_SCOPE_KEYS);
  sameKeys('levels[0]', plan.levels[0], TEST_PLAN_LEVEL_KEYS);
  sameKeys('schedule[0]', plan.schedule[0], TEST_PLAN_SCHEDULE_KEYS);
  sameKeys('plans[0]', plan.plans[0], TEST_PLAN_PLAN_KEYS);
  sameKeys('roles[0]', plan.roles[0], TEST_PLAN_ROLE_KEYS);
  check('提示标准文本', plan.standard === 'ISO/IEC/IEEE 29119-3（测试计划）', plan.standard);
  check('scope.requirements = 5', plan.scope.requirements === 5, plan.scope.requirements);
  check('scope.testcases = 2', plan.scope.testcases === 2, plan.scope.testcases);
  check('scope.executions = 1', plan.scope.executions === 1, plan.scope.executions);
  check('scope.platforms 为空数组', Array.isArray(plan.scope.platforms) && plan.scope.platforms.length === 0);
  check('scope.capabilities 为空对象', keysOf(plan.scope.capabilities) === '');
  check('levels 共 4 级', plan.levels.length === 4, plan.levels.length);
  check('单元/集成级为缺口', plan.levels[0].covered === false && plan.levels[1].covered === false);
  check('系统级依据含用例/执行数',
    plan.levels[2].evidence === '用例 2 条；执行 1 次；接口/UI/桌面/移动平台执行', plan.levels[2].evidence);
  check('schedule 日期为 YYYY-MM-DD', plan.schedule[0].start === '2026-11-01', plan.schedule[0].start);
  check('schedule 空日期为空串', plan.schedule[0].end === '', plan.schedule[0].end);
  check('plan.next_run 为 Django isoformat',
    plan.plans[0].next_run === '2026-11-22T02:00:00+00:00', plan.plans[0].next_run);
  check('plan.next_run 空值为空串', plan.plans[1].next_run === '', plan.plans[1].next_run);
  check('exit_criteria 门禁阈值 80%', plan.exit_criteria[0] === '需求覆盖率 ≥ 80%（门禁阈值）', plan.exit_criteria[0]);
  check('exit_criteria 带发布判断结论',
    plan.exit_criteria[3] === '发布判断结论为 go（当前：review）', plan.exit_criteria[3]);
  check('risks 与 Django 现状一致（恒空）', Array.isArray(plan.risks) && plan.risks.length === 0);
  check('roles.Owner 取项目 owner', plan.roles[0].user === 'steven', plan.roles[0]);
  check('markdown 含标题与平台行',
    plan.markdown.startsWith('# 测试计划 · 演示项目（DEMO）') && plan.markdown.includes('- 平台：未识别'));
  check('markdown 含缺口表行',
    plan.markdown.includes('| 单元测试 | 否（缺口） | 平台不执行 SUT 自身单测（缺口，见未完成任务 #6） |'));
  check('markdown 含 9 个章节', (plan.markdown.match(/^## /gm) || []).length === 9,
    (plan.markdown.match(/^## /gm) || []).length);

  // ---------- process-audit ----------
  console.log('\n[process-audit] standards.process_audit');
  const audit = await service.processAudit(1);
  sameKeys('顶层', audit, PROCESS_AUDIT_KEYS);
  sameKeys('rows[0]', audit.rows[0], PROCESS_AUDIT_ROW_KEYS);
  sameKeys('summary', audit.summary, PROCESS_AUDIT_SUMMARY_KEYS);
  check('条款数 11', audit.rows.length === 11, audit.rows.length);
  check('summary.total = 11', audit.summary.total === 11, audit.summary.total);
  check('无知识库 → 测试计划 missing',
    audit.rows[1].status === 'missing' && audit.rows[1].evidence === '未构建知识库，无法生成计划',
    audit.rows[1]);
  check('有执行 → 监控与控制 supported', audit.rows[2].status === 'supported', audit.rows[2]);
  check('有安全高危 → 风险与决策 supported', audit.rows[3].status === 'supported', audit.rows[3]);
  check('执行条款 evidence 带缺口证据',
    audit.rows[6].evidence === '1 次执行，证据可回查；单元/集成测试级别：未导入 JUnit 报告（缺口）',
    audit.rows[6].evidence);
  check('无评审 → 评审与反哺 missing', audit.rows[10].status === 'missing', audit.rows[10]);
  check('状态计数自洽',
    audit.summary.supported + audit.summary.partial + audit.summary.missing === audit.rows.length);

  // ---------- 404 ----------
  console.log('\n[404] 不存在的项目');
  let notFoundStatus = 0;
  try {
    await service.effectiveness(999);
  } catch (err) {
    notFoundStatus = err && err.getStatus ? err.getStatus() : -1;
  }
  check('未知项目抛 404', notFoundStatus === 404, notFoundStatus);

  console.log(`\n[check-insights] ${failures === 0 ? '全部通过' : `${failures} 项失败`}`);
  process.exit(failures === 0 ? 0 : 1);
})().catch((err) => {
  console.error('[check-insights] 运行异常：', err);
  process.exit(2);
});
