/**
 * ISO/IEC/IEEE 29119-3 测试计划
 * （Django apps/projects/standards.py::build_test_plan + render_test_plan 的对等实现）。
 *
 * 输出键与 Django 完全一致：standard / project / scope / references / levels /
 * environments / schedule / plans / entry_criteria / exit_criteria / roles /
 * deliverables / risks / limitations / markdown。
 *
 * 已知字段差异（不改 prisma schema，见 docs/nestjs-parity.md）：
 * - `ProjectKnowledge`、`TestLevelRun` 未进 Prisma schema → 知识库派生的
 *   `scope.platforms` / `scope.capabilities` 为空（[] / {}），单元/集成级恒为缺口；
 * - `Project.gate_enabled` / `gate_min_coverage` 未进 schema → 用 Django 的字段默认值
 *   （false / 0.8），输出的门禁文案因此与「未配置门禁」的项目一致；
 * - Django 里 `risk.ranking(...)` 在 risk.py 中并不存在（只有 `rank`），异常被 try 吞掉，
 *   所以 Django 的 `risks` **恒为 []**；本实现沿用同一口径（等价，不是空实现）。
 */
import { dateOnly, djangoIso } from './util';

export const TEST_PLAN_STANDARD = 'ISO/IEC/IEEE 29119-3（测试计划）';

export interface TestLevelRunFacts {
  level: string;
  source: string;
  total: number;
  passed: number;
  failed: number;
  report: Record<string, any>;
}

export interface TestPlanInput {
  project: { id: number; name: string; key: string; ownerUsername: string };
  requirements: number;
  testcases: number;
  executions: number;
  /** 知识库 stack_profile.platforms；无知识库表时为空。 */
  platforms: string[];
  /** 知识库 capability_matrix.summary；无知识库表时为空对象。 */
  capabilities: Record<string, any>;
  iterations: Array<{ name: string; status: string; startDate?: Date | string | null; endDate?: Date | string | null }>;
  plans: Array<{ id: number; name: string; nextRunAt?: Date | string | null; scheduleEnabled: boolean }>;
  /** Django Project.gate_enabled（未迁移 → false）。 */
  gateEnabled: boolean;
  /** Django Project.gate_min_coverage（未迁移 → 0.8）。 */
  gateMinCoverage: number;
  /** release.decide().verdict；空串 → 前端/文案显示「未计算」。 */
  verdict: string;
  risks: Array<{ requirement?: string; score?: number; reasons?: string[] }>;
  unitRun?: TestLevelRunFacts | null;
  integrationRun?: TestLevelRunFacts | null;
}

function levelEvidence(run: TestLevelRunFacts): string {
  // 平台自执行（sut-run）与外部 JUnit 导入必须分开表述，避免把「平台跑的」写成「导入的」
  if ((run.source || '') === 'sut-run') {
    const cmd = ((run.report ?? {}).command || '').toString().trim() || '（未记录命令）';
    return `平台执行命令 ${cmd}，${run.passed} 条通过`;
  }
  return `导入 ${run.total} 条 JUnit，通过 ${run.passed}/失败 ${run.failed}`;
}

export function buildTestPlan(input: TestPlanInput): any {
  const unitRun = input.unitRun ?? null;
  const integrationRun = input.integrationRun ?? null;
  const platforms = input.platforms;

  const levels = [
    {
      level: '单元测试',
      covered: Boolean(unitRun),
      evidence: unitRun
        ? levelEvidence(unitRun)
        : '平台不执行 SUT 自身单测（缺口，见未完成任务 #6）',
      approach: unitRun
        ? '开发侧产出 JUnit 报告，平台导入并统计（只消费，不执行）'
        : '由开发侧负责；平台只消费其报告（未接入）',
    },
    {
      level: '集成测试',
      covered: Boolean(integrationRun),
      evidence: integrationRun
        ? levelEvidence(integrationRun)
        : '通过接口/协议适配间接覆盖；无独立集成测试编排',
      approach: integrationRun
        ? '接口链路 + JUnit 报告导入统计'
        : '接口链路 + DB/队列检查（部分）',
    },
    {
      level: '系统测试',
      covered: true,
      evidence: `用例 ${input.testcases} 条；执行 ${input.executions} 次；接口/UI/桌面/移动平台执行`,
      approach: '用例设计 → 代码执行 → 数据/日志断言 → 归因/建单',
    },
    {
      level: '验收测试',
      covered: true,
      evidence: `验收标准来自需求；发布门禁 ${input.gateEnabled ? '已启用' : '未启用'}`,
      approach: '风险排序 + 覆盖率 + 缺陷阻断 + 发布判断',
    },
  ];

  const environments = platforms.map((p) => ({
    platform: p,
    adapter: p === 'web' || p === 'api' ? '已接入' : '见能力矩阵',
  }));

  const entryCriteria = [
    '需求已入库并挂接用例（追溯链可查）',
    '被测环境可访问；执行所需驱动/服务已就绪（否则 409，不伪造）',
    '数据库 DSN 已配置（数据断言需要；缺省不执行）',
    '用例与代码版本已冻结（计划快照）',
  ];

  const exitCriteria = [
    `需求覆盖率 ≥ ${Math.trunc(input.gateMinCoverage * 100)}%（门禁阈值）`,
    '阻断级缺陷清零；失败用例有归因',
    '数据断言与日志断言无未解释失败',
    `发布判断结论为 go（当前：${input.verdict || '未计算'}）`,
  ];

  const plan: any = {
    standard: TEST_PLAN_STANDARD,
    project: { id: input.project.id, name: input.project.name, key: input.project.key },
    scope: {
      requirements: input.requirements,
      testcases: input.testcases,
      executions: input.executions,
      platforms,
      capabilities: input.capabilities,
    },
    references: ['项目创建概念图纸 v1.2', 'README（PRD）', '项目知识库快照'],
    levels,
    environments,
    schedule: input.iterations.map((i) => ({
      iteration: i.name,
      status: i.status,
      start: dateOnly(i.startDate),
      end: dateOnly(i.endDate),
    })),
    plans: input.plans.map((p) => ({
      id: p.id,
      name: p.name,
      next_run: djangoIso(p.nextRunAt),
      schedule_enabled: Boolean(p.scheduleEnabled),
    })),
    entry_criteria: entryCriteria,
    exit_criteria: exitCriteria,
    roles: [
      { role: 'Owner', user: input.project.ownerUsername || '' },
      { role: '测试执行', user: '平台自动化' },
    ],
    deliverables: ['测试计划（本文件）', '执行证据（截图/日志/响应）', '缺陷单',
      'ISO 29119 测试报告', '发布判断'],
    risks: input.risks,
    limitations: (unitRun && integrationRun
      ? ['单元/集成级来自开发侧导入的 JUnit 报告，平台未自行执行该级别用例']
      : ['单元/集成级测试未覆盖（缺口）'])
      .concat(['移动/桌面真机未实测时，相关计划项标记为待验证']),
  };
  plan.markdown = renderTestPlan(plan);
  return plan;
}

/** 与 Django standards.py::render_test_plan 逐行对齐。 */
export function renderTestPlan(plan: any): string {
  const p = plan.project;
  const lines: string[] = [
    `# 测试计划 · ${p.name}（${p.key}）`, '',
    `> ${plan.standard}　生成于真实项目数据；缺口已显式标注。`, '',
    '## 1. 范围', '',
    `- 需求：${plan.scope.requirements} 条；用例：${plan.scope.testcases} 条；`
      + `执行：${plan.scope.executions} 次`,
    `- 平台：${plan.scope.platforms.join(', ') || '未识别'}`, '',
    '## 2. 测试级别', '', '| 级别 | 覆盖 | 依据 |', '|---|---|---|',
  ];
  for (const lv of plan.levels) {
    lines.push(`| ${lv.level} | ${lv.covered ? '是' : '否（缺口）'} | ${lv.evidence} |`);
  }
  lines.push('', '## 3. 环境', '');
  for (const env of plan.environments) {
    lines.push(`- ${env.platform}：${env.adapter}`);
  }
  lines.push('', '## 4. 进度', '');
  for (const s of plan.schedule) {
    lines.push(`- ${s.iteration}（${s.status}）${s.start} → ${s.end}`);
  }
  for (const p2 of plan.plans) {
    lines.push(`- 计划 ${p2.name}：下次 ${p2.next_run || '未排期'}；定时${p2.schedule_enabled ? '开' : '关'}`);
  }
  lines.push('', '## 5. 入口准则', '');
  for (const x of plan.entry_criteria) lines.push(`- ${x}`);
  lines.push('', '## 6. 出口准则', '');
  for (const x of plan.exit_criteria) lines.push(`- ${x}`);
  lines.push('', '## 7. 交付物', '');
  for (const x of plan.deliverables) lines.push(`- ${x}`);
  lines.push('', '## 8. 风险（前 8）', '');
  for (const r of plan.risks) {
    lines.push(`- ${r.requirement}：${r.score}（${(r.reasons || []).join('；') || '—'}）`);
  }
  lines.push('', '## 9. 局限', '');
  for (const x of plan.limitations) lines.push(`- ${x}`);
  return lines.join('\n');
}
